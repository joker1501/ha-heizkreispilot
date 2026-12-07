from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from .layout import DOMAIN
from .runtime import room_thermostats

RADIATOR = (
    "radiator_control",
    "radiator_room_celsius",
    "radiator_head_celsius",
    "radiator_command_celsius",
    "radiator_offset_celsius",
    "radiator_sensor_feed",
)


def hub_device(entry):
    """Device for what concerns the whole installation."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_hub")},
        name=entry.title,
        entry_type=DeviceEntryType.SERVICE,
    )


async def async_setup_entry(hass, entry, async_add_entities):
    rt = entry.runtime_data
    entities = []
    for group, kind in (("rooms", "room"), ("pumps", "pump")):
        for key, item in rt.profile[group].items():
            entities.append(Status(rt, kind + "_" + key, item))
    if rt.profile.get("setback"):
        entities.append(Setback(rt))
    rooms = room_thermostats(hass, entry, rt.profile)
    for key, rule in rt.profile.get("comfort", {}).items():
        signal = "comfort_" + key
        # The profile of a room shares the room's device.
        room = rooms.get(rule["target"])
        home = ("room_" + room, rt.profile["rooms"][room]["name"]) if room else None
        kinds = [ComfortStatus, ComfortPhase]
        if rule.get("boost"):
            kinds.append(BoostEnd)
        if rule.get("override_minutes"):
            kinds.append(OverrideEnd)
        if rule.get("radiator"):
            kinds.append(RadiatorTarget)
        entities.extend(kind(rt, signal, rule, home) for kind in kinds)
    async_add_entities(entities)


class Status(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    # Shown live but kept out of the database: forecasts and pump readings
    # change with almost every update and would store a new attribute set each time.
    _unrecorded_attributes = frozenset(
        {
            "predicted_min",
            "predicted_max",
            "requested_seconds",
            "wait_seconds",
            "feedback",
            "tout",
            "tflow",
            "c_out",
            "c_flow",
        }
    )

    def __init__(self, rt, key, item, home=None):
        self.rt, self.key, self.item = rt, key, item
        device, name = home or (key, item["name"])
        self._attr_translation_key = (
            "room_decision" if key.startswith("room_") else "pump_status"
        )
        self._attr_unique_id = f"{rt.entry.entry_id}_{key}_status"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{rt.entry.entry_id}_{device}")}, name=name
        )
        if item.get("kind") == "pressure":
            self._attr_native_unit_of_measurement = "m"
        elif item.get("kind") == "relay":
            self._attr_device_class = "enum"
            self._attr_options = ["on", "off"]
        if key.startswith("room_"):
            self._attr_device_class = "enum"
            self._attr_options = [
                "starting",
                "stop",
                "paused",
                "fallback",
                "heat",
                "hold",
                "extend",
                "wait",
            ]

    async def async_added_to_hass(self):
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self.rt.signal(self.key), self.changed)
        )

    @callback
    def changed(self):
        self.async_write_ha_state()

    @property
    def native_value(self):
        data = self.rt.reports.get(self.key, {})
        return (
            data.get("decision", "starting")
            if self.key.startswith("room_")
            else data.get("target")
        )

    @property
    def extra_state_attributes(self):
        return {"active_control": self.rt.active, **self.rt.reports.get(self.key, {})}


class Setback(SensorEntity):
    """Night setback of the heat source as entered, for a dashboard."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "setback"

    def __init__(self, rt):
        night = rt.profile["setback"]
        self._attr_unique_id = f"{rt.entry.entry_id}_hub_setback"
        self._attr_device_info = hub_device(rt.entry)
        self._attr_native_value = (
            f"{night['start']}–{night['end']} · −{night['delta']:g} °C"
        )


class ComfortStatus(Status):
    """Calculated profile target is available even in observation mode.

    Only this sensor carries the profile attributes; the radiator details sit on
    RadiatorTarget, so a new room reading does not rewrite the profile target."""

    _unrecorded_attributes = frozenset(
        {"boost_remaining_minutes", "override_remaining_minutes"}
    )

    def __init__(self, rt, key, rule, home=None):
        super().__init__(rt, key, rule, home)
        self._attr_translation_key = "comfort_target"
        self._attr_native_unit_of_measurement = "°C"
        self._attr_device_class = "temperature"

    @property
    def native_value(self):
        return self.rt.reports.get(self.key, {}).get("target_celsius")

    @property
    def extra_state_attributes(self):
        report = self.rt.reports.get(self.key, {})
        return {
            "active_control": self.rt.active,
            **{k: v for k, v in report.items() if k not in RADIATOR},
        }


class ComfortPhase(Status):
    """Reason for the effective target, suitable for a dashboard tile."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [
        "starting",
        "fixed",
        "home",
        "away",
        "waiting",
        "unknown",
        "guest",
        "device",
        "boost",
        "window",
        "manual",
        "override",
        "manual_unavailable",
        "schedule",
        "external",
        "source_paused",
        "source_unavailable",
        "error",
    ]

    def __init__(self, rt, key, rule, home=None):
        super().__init__(rt, key, rule, home)
        self._attr_unique_id = f"{rt.entry.entry_id}_{key}_phase"
        self._attr_translation_key = "comfort_phase"

    @property
    def native_value(self):
        return self.rt.reports.get(self.key, {}).get("phase", "starting")

    @property
    def extra_state_attributes(self):
        return None


class BoostEnd(Status):
    """Timestamp for the end of the current timed boost."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, rt, key, rule, home=None):
        super().__init__(rt, key, rule, home)
        self._attr_unique_id = f"{rt.entry.entry_id}_{key}_boost_end"
        self._attr_translation_key = "boost_end"

    @property
    def native_value(self):
        value = self.rt.reports.get(self.key, {}).get("boost_ends_at")
        return datetime.fromisoformat(value) if value else None

    @property
    def extra_state_attributes(self):
        return None


class OverrideEnd(Status):
    """Timestamp until a setpoint changed at the thermostat is kept."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, rt, key, rule, home=None):
        super().__init__(rt, key, rule, home)
        self._attr_unique_id = f"{rt.entry.entry_id}_{key}_override_end"
        self._attr_translation_key = "override_end"

    @property
    def native_value(self):
        value = self.rt.reports.get(self.key, {}).get("override_ends_at")
        return datetime.fromisoformat(value) if value else None

    @property
    def extra_state_attributes(self):
        return None


class RadiatorTarget(ComfortStatus):
    """Report the adjusted thermostat command separately from the room setpoint."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    # Readings that follow every sensor update stay live-only.
    _unrecorded_attributes = frozenset(
        {"radiator_room_celsius", "radiator_head_celsius"}
    )

    def __init__(self, rt, key, rule, home=None):
        super().__init__(rt, key, rule, home)
        self._attr_unique_id = f"{rt.entry.entry_id}_{key}_radiator_target"
        self._attr_translation_key = "radiator_target"

    @property
    def native_value(self):
        return self.rt.reports.get(self.key, {}).get("radiator_command_celsius")

    @property
    def extra_state_attributes(self):
        report = self.rt.reports.get(self.key, {})
        return {
            "active_control": self.rt.active,
            **{k: report[k] for k in RADIATOR if k in report},
        }
