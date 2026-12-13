"""The installation as the dashboard card shows and changes it. No HA imports."""

from .layout import BOOST_MINUTES, DAYS, require, room_valves, valves_for

# What the card may change. Which sensor, valve or thermostat belongs to a room
# stays in the dialogs: those are checked against the running installation.
RULE_FIELDS = (
    "home",
    "people",
    "away",
    "delay",
    "slots",
    "windows",
    "window_temp",
    "window_minutes",
    "device",
    "device_temp",
    "device_start",
    "device_end",
    "boost",
    "boost_temp",
    "boost_minutes",
    "override_minutes",
)
PUMP_FIELDS = (
    "head_min",
    "head_max",
    "head_per_valve",
    "night_head_max",
    "night_start",
    "night_end",
    "deadband",
)
WHOLE = ("boost_minutes", "override_minutes")


def template(language="de"):
    """A dashboard view that holds the card; the card finds the rooms itself."""
    title = "Heizung" if language.startswith("de") else "Heating"
    view = {
        "title": title,
        "path": "heizung",
        "icon": "mdi:heating-coil",
        "type": "panel",
        "cards": [{"type": "custom:heizkreispilot-card"}],
    }
    return {"views": [view]}


def describe(profile, find, thermostats, active):
    """Rooms, radiators and the installation with their entities and settings.

    find(kind, key) gives the entity id of a sensor of the integration, or None
    while it does not exist. thermostats maps the thermostat that carries a
    room's setpoint to that room."""
    comfort = profile.get("comfort", {})
    by_room = {room: target for target, room in thermostats.items()}
    bound = {
        thermostats[rule["target"]]: key
        for key, rule in comfort.items()
        if rule["target"] in thermostats
    }

    def rule_part(key):
        if key is None:
            return {"rule": None, "settings": None, "phase": None, "target": None}
        return {
            "rule": key,
            "settings": comfort[key],
            "phase": find("phase", key),
            "target": find("target", key),
        }

    rooms = []
    for key, room in profile["rooms"].items():
        rooms.append(
            {
                "id": "room_" + key,
                "name": room["name"],
                "kind": "floor",
                "circuit": room["circuit"],
                "climate": by_room.get(key),
                "valve": room["valve"],
                "valves": room_valves(room),
                "decision": find("decision", key),
                **rule_part(bound.get(key)),
            }
        )
    for key, rule in comfort.items():
        if key not in bound.values():
            rooms.append(
                {
                    "id": "rule_" + key,
                    "name": rule["name"],
                    "kind": "radiator",
                    "circuit": None,
                    "climate": rule["target"],
                    "valve": None,
                    "valves": [],
                    "decision": None,
                    **rule_part(key),
                }
            )
    pumps = [
        {
            **pump,
            "key": key,
            "status": find("pump", key),
            "valves": valves_for(profile, pump),
        }
        for key, pump in profile["pumps"].items()
    ]
    return {
        "active": active,
        "circuits": {key: item["name"] for key, item in profile["circuits"].items()},
        "rooms": rooms,
        "pumps": pumps,
        "setback": profile.get("setback"),
        "outdoor": profile.get("outdoor"),
        "flow": profile.get("flow"),
        "problem": find("problem"),
    }


def change_rule(rule, patch):
    """Apply what the card changed to a room's rules. An empty value removes."""
    require(
        isinstance(patch, dict) and set(patch) <= set(RULE_FIELDS), "invalid_profile"
    )
    # A thermostat that follows another one has no rules of its own.
    require(not rule.get("reference"), "conflicting_profile")
    for field, value in patch.items():
        if field in WHOLE and type(value) is float and value.is_integer():
            value = int(value)
        if field == "slots" and isinstance(value, list):
            value = [
                {**item, "days": [d for d in DAYS if d in item["days"]]}
                if isinstance(item, dict) and isinstance(item.get("days"), list)
                else item
                for item in value
            ]
        if (
            value is None
            or value == ""
            or value == []
            or (field == "override_minutes" and not value)
        ):
            # Left empty: the rule is off. A 0 is a value (no waiting time).
            rule.pop(field, None)
        else:
            rule[field] = value
    if not rule.get("people") and not rule.get("home_signal"):
        # Nobody to be away: the lower target has no meaning.
        rule.pop("away", None)
        rule.pop("delay", None)
    if not rule.get("windows"):
        rule.pop("window_temp", None)
        rule.pop("window_minutes", None)
    if not rule.get("device"):
        rule.pop("device_temp", None)
        rule.pop("device_start", None)
        rule.pop("device_end", None)
    if rule.get("boost") and isinstance(rule.get("home"), (int, float)):
        # A trigger needs both values; without them it starts the usual boost.
        rule.setdefault("boost_temp", min(35.0, rule["home"] + 2))
        rule.setdefault("boost_minutes", BOOST_MINUTES)
    return rule


def change_pump(pump, patch):
    """Heads, night limit and threshold of a pressure pump."""
    require(
        isinstance(patch, dict)
        and set(patch) <= set(PUMP_FIELDS)
        and pump.get("kind") == "pressure",
        "invalid_profile",
    )
    pump.update(patch)
    return pump


def change_setback(profile, night):
    """Night setback of the heat source; none or a difference of 0 removes it."""
    require(night is None or isinstance(night, dict), "invalid_profile")
    if not night or not night.get("delta"):
        profile.pop("setback", None)
    else:
        profile["setback"] = dict(night)
    return profile
