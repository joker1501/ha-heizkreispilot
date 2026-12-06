"""Portable installation profile. It contains bindings only, never service names or paths."""

import math
import re

DOMAIN = "heizkreispilot"
ID = re.compile(r"[a-z0-9_]{1,80}\Z")
CLOCK = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d\Z")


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


def validate(data):
    require(
        isinstance(data, dict)
        and type(data.get("version")) is int
        and data["version"] == 1,
        "invalid_profile",
    )
    require(
        set(data)
        <= {"version", "circuits", "rooms", "pumps", "outdoor", "flow", "comfort"},
        "invalid_profile",
    )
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
                "driver",
                "source",
                "extend",
                "delay",
                "band",
                "max_duty",
                "model",
            },
            "invalid_profile",
        )
        require(r.get("circuit") in circuits, "invalid_circuit")
        entity(r.get("sensor"), "sensor")
        claim(entity(r.get("valve"), "switch"))
        if r.get("source"):
            claim(entity(r["source"], "climate"))
        require(r.get("driver") in ("homematic", "switch"), "invalid_driver")
        require(type(r.get("extend", False)) is bool, "invalid_profile")
        number(r.get("delay"), 30, 600, integer=True)
        number(r.get("band", 0.25), 0.05, 2)
        number(r.get("max_duty", 0.9), 0.5, 1.0)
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
            <= {"name", "target", "home", "away", "people", "delay", "reference"},
            "invalid_profile",
        )
        require(
            isinstance(rule.get("name"), str) and 0 < len(rule["name"].strip()) <= 100,
            "invalid_name",
        )
        claim(entity(rule.get("target"), "climate"))
        if rule.get("reference"):
            entity(rule["reference"], "climate")
            require(not rule.get("people"), "conflicting_profile")
        number(rule.get("home"), 5, 35)
        people = rule.get("people", [])
        require(isinstance(people, list), "invalid_profile")
        for person in people:
            entity(person, "person")
        if people:
            number(rule.get("away"), 5, 35)
            number(rule.get("delay", 30), 0, 1440)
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
        ids.update((r["sensor"], r["valve"], r.get("source")))
    for p in profile["pumps"].values():
        ids.update((p["entity"], p.get("mode"), p.get("control")))
        ids.update(p.get("measured_" + f) for f in ("flow", "head", "power", "rpm"))
    return ids - {None, ""}


def valves_for(profile, pump):
    return [
        r["valve"]
        for r in profile["rooms"].values()
        if r["circuit"] in pump["circuits"]
    ]
