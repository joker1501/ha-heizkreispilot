"""Find thermostats of an earlier setup that still switch a valve of this installation.

HA reveals the switch of a generic thermostat through its config entry ("heater") or,
for YAML thermostats, through the entity object. Other thermostats sometimes name it
in their attributes. The earlier FBH-KI setup paired climate.thermostat_ki_<room>
with switch.heizungsaktor_<room>; that naming counts as a binding as well.
"""

from homeassistant.components.climate.const import DATA_COMPONENT
from homeassistant.helpers import entity_registry as er

from .layout import DOMAIN, room_valves

PAIRS = (("climate.thermostat_ki_", "switch.heizungsaktor_"),)
# Only a thermostat switched off no longer drives its heater.
RELEASED = ("off",)


def _ids(value, domain):
    values = value if isinstance(value, (list, tuple, set)) else [value]
    return {
        v
        for v in values
        if isinstance(v, str) and v.startswith(domain + ".") and " " not in v
    }


def bindings(hass, state):
    """Return (switches, sensor) a climate entity controls as far as HA shows it."""
    switches, sensor = set(), None
    row = er.async_get(hass).async_get(state.entity_id)
    if row and row.config_entry_id:
        entry = hass.config_entries.async_get_entry(row.config_entry_id)
        if entry:
            settings = {**entry.data, **entry.options}
            switches |= _ids(settings.get("heater"), "switch")
            sensor = next(iter(_ids(settings.get("target_sensor"), "sensor")), None)
    component = hass.data.get(DATA_COMPONENT)
    entity = component.get_entity(state.entity_id) if component else None
    if entity is not None:
        switches |= _ids(getattr(entity, "heater_entity_id", None), "switch")
        sensor = sensor or next(
            iter(_ids(getattr(entity, "sensor_entity_id", None), "sensor")), None
        )
    for value in state.attributes.values():
        switches |= _ids(value, "switch")
    for climate, switch in PAIRS:
        if state.entity_id.startswith(climate):
            switches.add(switch + state.entity_id.removeprefix(climate))
    return switches, sensor


def foreign_climates(hass):
    registry = er.async_get(hass)
    for state in hass.states.async_all("climate"):
        row = registry.async_get(state.entity_id)
        if row is None or row.platform != DOMAIN:
            yield state


def conflicts(hass, profile):
    """Valves of the profile that another thermostat can still switch."""
    valves = {v for r in profile["rooms"].values() for v in room_valves(r)}
    found = {}
    for state in foreign_climates(hass):
        if state.state in RELEASED:
            continue
        for valve in bindings(hass, state)[0] & valves:
            found.setdefault(valve, []).append(state.entity_id)
    return {valve: sorted(found[valve]) for valve in sorted(found)}


def candidates(hass):
    """Thermostats whose switch exists, for the takeover assistant."""
    result = {}
    for state in foreign_climates(hass):
        switches, sensor = bindings(hass, state)
        switches = sorted(s for s in switches if hass.states.get(s) is not None)
        if switches:
            result[state.entity_id] = (switches[0], sensor)
    return result
