"""Portable installation profile. It contains bindings only, never service names or paths."""

import math
import re

DOMAIN = "heizkreispilot"
ID = re.compile(r"[a-z0-9_]{1,80}\Z")
SIGNAL_DOMAINS = ("binary_sensor", "input_boolean", "switch", "light")
# A device that brings comfort while it is on may also be a player.
DEVICE_DOMAINS = (*SIGNAL_DOMAINS, "media_player")
EXTRA_FIELDS = {
    "home_signal",
    "guest",
    "schedule",
    "scheduled",
    "manual",
    "manual_value",
    "device",
    "device_temp",
    "device_start",
    "device_end",
    "boost",
    "boost_temp",
    "boost_minutes",
    "windows",
    "window_temp",
    "window_minutes",
    "override_minutes",
}
CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d\Z")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEVICE_PROGRAM = ("ignore", "warn", "force_manual")
MAX_SLOTS = 24
# Length of a boost started by hand while the room names none, and the longest.
BOOST_MINUTES = 60
BOOST_MAX_MINUTES = 240
# How long a setpoint chosen in the card stays in a room that follows a plan,
# while the room names no time of its own.
HOLD_MINUTES = 120
# With one of these a room follows a plan; without, its target is one value.
PLAN_FIELDS = ("people", "home_signal", "slots", "schedule", "device", "manual")


# A room may have more than one loop at the manifold.
MAX_ROOM_VALVES = 6


def room_valves(room):
    """All valves of a room; the first one names the room for the control."""
    return [room["valve"], *room.get("more_valves", ())]


def blank():
    return {"version": 1, "circuits": {}, "rooms": {}, "pumps": {}}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(value, low, high, *, integer=False):
    require(
        type(value) in (int, float) and math.isfinite(value) and low <= value <= high,
        "numeric_range",
    )
    require(not integer or int(value) == value, "whole_number")
    return value


def entity(value, *domains):
    require(isinstance(value, str) and "." in value, "invalid_entity")
    domain, key = value.split(".", 1)
    require(domain in domains and re.fullmatch(r"[a-z0-9_]+", key), "invalid_entity")
    return value


def slot(value):
    """One time window: weekdays of its start, HH:MM to HH:MM, target in °C.

    An end before the start runs past midnight into the next day."""
    require(
        isinstance(value, dict)
        and set(value) == {"days", "start", "end", "temperature"},
        "invalid_profile",
    )
    days = value["days"]
    require(
        isinstance(days, list)
        and days
        and all(d in DAYS for d in days)
        and len(days) == len(set(days)),
        "invalid_days",
    )
    require(
        all(
            isinstance(value[f], str) and CLOCK.fullmatch(value[f])
            for f in ("start", "end")
        )
        and value["start"] != value["end"],
        "invalid_time",
    )
    number(value["temperature"], 5, 35)
    return value


def validate(data):
    require(
        isinstance(data, dict)
        and type(data.get("version")) is int
        and data["version"] == 1,
        "invalid_profile",
    )
    require(
        set(data)
        <= {
            "version",
            "circuits",
            "rooms",
            "pumps",
            "outdoor",
            "flow",
            "comfort",
            "setback",
        },
        "invalid_profile",
    )
    if "setback" in data:
        # Night setback of the heat source: floor rooms follow it and plan ahead.
        night = data["setback"]
        require(
            isinstance(night, dict) and set(night) == {"start", "end", "delta"},
            "invalid_profile",
        )
        require(
            all(
                isinstance(night[f], str) and CLOCK.fullmatch(night[f])
                for f in ("start", "end")
            )
            and night["start"] != night["end"],
            "invalid_time",
        )
        number(night["delta"], 0.1, 10)
    for group in ("circuits", "rooms", "pumps"):
        items = data.get(group)
        require(isinstance(items, dict), "invalid_profile")
        for key, item in items.items():
            require(
                isinstance(key, str) and ID.fullmatch(key) and isinstance(item, dict),
                "invalid_profile",
            )
            require(
                isinstance(item.get("name"), str)
                and 0 < len(item["name"].strip()) <= 100,
                "invalid_name",
            )
    for field in ("outdoor", "flow"):
        if data.get(field):
            entity(data[field], "sensor")
    occupied = set()

    def claim(value):
        require(value not in occupied, "duplicate_entity")
        occupied.add(value)

    circuits = data["circuits"]
    for key, c in circuits.items():
        require(set(c) <= {"name", "limit"}, "invalid_profile")
        require(
            key.isascii() and key.isdecimal() and str(int(key)) == key and int(key) > 0,
            "invalid_circuit",
        )
        number(c.get("limit"), 1, 10000, integer=True)
    for r in data["rooms"].values():
        require(
            set(r)
            <= {
                "name",
                "circuit",
                "sensor",
                "valve",
                "more_valves",
                "driver",
                "source",
                "extend",
                "delay",
                "band",
                "max_duty",
                "model",
                "setpoint",
                "lookahead",
            },
            "invalid_profile",
        )
        require(r.get("circuit") in circuits, "invalid_circuit")
        entity(r.get("sensor"), "sensor")
        claim(entity(r.get("valve"), "switch"))
        if "more_valves" in r:
            more = r["more_valves"]
            require(
                isinstance(more, list) and 0 < len(more) < MAX_ROOM_VALVES,
                "invalid_profile",
            )
            for valve in more:
                claim(entity(valve, "switch"))
            # All valves of a room open together and each takes a place.
            require(
                len(more) < int(circuits[r["circuit"]].get("limit", 0)),
                "limit_below_valves",
            )
        if r.get("source"):
            claim(entity(r["source"], "climate"))
        require(r.get("driver") in ("homematic", "switch"), "invalid_driver")
        require(type(r.get("extend", False)) is bool, "invalid_profile")
        require(type(r.get("lookahead", True)) is bool, "invalid_profile")
        number(r.get("delay"), 30, 600, integer=True)
        number(r.get("band", 0.25), 0.05, 2)
        number(r.get("max_duty", 0.9), 0.5, 1.0)
        if "setpoint" in r:
            number(r["setpoint"], 5, 35)
        if "model" in r:
            model = r["model"]
            require(
                isinstance(model, dict)
                and set(model)
                == {
                    "gain",
                    "loss",
                    "bias",
                    "tau_index",
                    "saved_at",
                    "validation_3h_rmse",
                    "validation_rmse",
                },
                "invalid_profile",
            )
            for f, lo, hi in (
                ("gain", 0.12, 2.4),
                ("loss", 0.001, 0.03),
                ("bias", -0.15, 0.15),
                ("saved_at", 0, 10**11),
                ("validation_3h_rmse", 0, 5),
                ("validation_rmse", 0, 5),
            ):
                number(model[f], lo, hi)
            number(model["tau_index"], 0, 4, integer=True)
    for p in data["pumps"].values():
        allowed = {"name", "kind", "circuits", "entity", "delay"}
        if p.get("kind") == "pressure":
            allowed.update(
                (
                    "mode",
                    "control",
                    "mode_value",
                    "control_value",
                    "head_min",
                    "head_max",
                    "night_head_max",
                    "head_per_valve",
                    "deadband",
                    "night_start",
                    "night_end",
                    "measured_flow",
                    "measured_head",
                    "measured_power",
                    "measured_rpm",
                )
            )
            for f in (
                "measured_flow",
                "measured_head",
                "measured_power",
                "measured_rpm",
            ):
                if p.get(f):
                    entity(p[f], "sensor")
        require(set(p) <= allowed, "invalid_profile")
        links = p.get("circuits")
        require(
            isinstance(links, list)
            and links
            and all(isinstance(k, str) and k in circuits for k in links)
            and len(links) == len(set(links)),
            "invalid_circuit",
        )
        number(p.get("delay"), 0, 900, integer=True)
        if p.get("kind") == "relay":
            claim(entity(p.get("entity"), "switch"))
        else:
            require(p.get("kind") == "pressure", "invalid_driver")
            claim(entity(p.get("entity"), "number"))
            entity(p.get("mode"), "select", "sensor")
            entity(p.get("control"), "select", "sensor")
            for f in ("mode_value", "control_value"):
                require(isinstance(p.get(f), str) and p[f].strip(), "invalid_profile")
            minimum = number(p.get("head_min"), 0.1, 50)
            maximum = number(p.get("head_max"), minimum, 50)
            number(p.get("night_head_max"), minimum, maximum)
            number(p.get("head_per_valve"), 0, 5)
            number(p.get("deadband", 0.3), 0.1, 2)
            for f in ("night_start", "night_end"):
                require(
                    isinstance(p.get(f), str) and CLOCK.fullmatch(p[f]), "invalid_time"
                )
    profiles = data.get("comfort", {})
    require(isinstance(profiles, dict), "invalid_profile")
    for key, rule in profiles.items():
        require(
            isinstance(key, str) and ID.fullmatch(key) and isinstance(rule, dict),
            "invalid_profile",
        )
        require(
            set(rule)
            <= (
                {"name", "target", "home", "away", "people", "delay", "reference"}
                | EXTRA_FIELDS
                | {"radiator", "slots", "device_program"}
            ),
            "invalid_profile",
        )
        require(
            isinstance(rule.get("name"), str) and 0 < len(rule["name"].strip()) <= 100,
            "invalid_name",
        )
        claim(entity(rule.get("target"), "climate"))
        if rule.get("reference"):
            entity(rule["reference"], "climate")
            require(
                not rule.get("people")
                and not EXTRA_FIELDS.intersection(rule)
                and "slots" not in rule,
                "conflicting_profile",
            )
        require(rule.get("device_program", "warn") in DEVICE_PROGRAM, "invalid_profile")
        radiator = rule.get("radiator")
        if radiator is not None:
            require(rule.get("reference") != rule["target"], "conflicting_profile")
            require(
                isinstance(radiator, dict)
                and set(radiator)
                <= {"sensor", "band", "limit", "timeout", "input", "selector"},
                "invalid_profile",
            )
            entity(radiator.get("sensor"), "sensor")
            number(radiator.get("band", 0.25), 0.1, 1)
            number(radiator.get("limit", 3), 0.5, 5)
            number(radiator.get("timeout", 180), 10, 360, integer=True)
            require(
                bool(radiator.get("input")) == bool(radiator.get("selector")),
                "radiator_pair",
            )
            if radiator.get("input"):
                claim(entity(radiator["input"], "number"))
                claim(entity(radiator["selector"], "select"))
        number(rule.get("home"), 5, 35)
        people = rule.get("people", [])
        require(isinstance(people, list), "invalid_profile")
        for person in people:
            entity(person, "person")
        if people or rule.get("home_signal"):
            number(rule.get("away"), 5, 35)
            number(rule.get("delay", 30), 0, 1440)
        for key in ("home_signal", "guest", "manual", "boost"):
            if key in rule:
                entity(rule[key], *SIGNAL_DOMAINS)
        if "device" in rule:
            entity(rule["device"], *DEVICE_DOMAINS)
        if "manual" in rule:
            entity(rule.get("manual_value"), "input_number", "number")
        if "schedule" in rule:
            entity(rule["schedule"], "schedule")
            number(rule.get("scheduled"), 5, 35)
        if "slots" in rule:
            require("schedule" not in rule, "slots_or_schedule")
            slots = rule["slots"]
            require(
                isinstance(slots, list) and 0 < len(slots) <= MAX_SLOTS,
                "invalid_profile",
            )
            for item in slots:
                slot(item)
        if "override_minutes" in rule:
            number(rule["override_minutes"], 0, 1440, integer=True)
        if "device" in rule:
            number(rule.get("device_temp"), 5, 35)
            start, end = rule.get("device_start"), rule.get("device_end")
            if start is not None or end is not None:
                require(
                    isinstance(start, str)
                    and isinstance(end, str)
                    and CLOCK.fullmatch(start)
                    and CLOCK.fullmatch(end)
                    and start != end,
                    "invalid_time",
                )
        if "boost" in rule:
            number(rule.get("boost_temp"), 5, 35)
            number(rule.get("boost_minutes"), 1, BOOST_MAX_MINUTES, integer=True)
        else:
            # A boost started by hand needs no trigger; its values may be kept.
            if "boost_temp" in rule:
                number(rule["boost_temp"], 5, 35)
            if "boost_minutes" in rule:
                number(rule["boost_minutes"], 1, BOOST_MAX_MINUTES, integer=True)
        if "windows" in rule:
            windows = rule["windows"]
            require(isinstance(windows, list) and windows, "invalid_profile")
            for window in windows:
                entity(window, "binary_sensor")
            number(rule.get("window_temp"), 5, 35)
            number(rule.get("window_minutes", 1), 0, 30)
    targets = {rule["target"] for rule in profiles.values()}
    for rule in profiles.values():
        reference = rule.get("reference")
        require(
            reference == rule["target"] or reference not in targets,
            "conflicting_profile",
        )
    return data


def input_ids(profile):
    ids = {profile.get("outdoor"), profile.get("flow")}
    for r in profile["rooms"].values():
        ids.update((r["sensor"], *room_valves(r), r.get("source")))
    for p in profile["pumps"].values():
        ids.update((p["entity"], p.get("mode"), p.get("control")))
        ids.update(p.get("measured_" + f) for f in ("flow", "head", "power", "rpm"))
    return ids - {None, ""}


def valves_for(profile, pump):
    return [
        valve
        for r in profile["rooms"].values()
        if r["circuit"] in pump["circuits"]
        for valve in room_valves(r)
    ]
