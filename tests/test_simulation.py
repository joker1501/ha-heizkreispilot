"""Characterisation test: a deterministic 24 h run of four rooms and a relay pump.

The references in tests/simulation/ hold every actuator command and notification,
each change of a room decision, the learned models and a fingerprint of the room
history. The run covers heating, continued and extended pulses, a setpoint
change, a thermostat switched off, a valve ignoring ON, model fitting and two
sensor outages, one of them bridged by the model fallback.

After an intended change of the control behaviour, regenerate the references
and review their diff before committing:

    python tests/test_simulation.py --update
"""

import hashlib
import importlib
import json
import math
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from test_plant import PKG

layout = importlib.import_module(PKG + ".layout")
engine = importlib.import_module(PKG + ".engine")
plant_module = importlib.import_module(PKG + ".plant")

REFERENCE = Path(__file__).with_name("simulation")
START = 1796475600.0
HOUR = 3600
# Keys look like the ones the options flow creates.
# key: name, circuit, driver, extend, start temperature, setpoint
ROOMS = {
    "5f0c1a": ("Bad", "1", "homematic", False, 19.0, 21.5),
    "9b72e4": ("Küche", "1", "switch", False, 20.5, 22.0),
    "c3d815": ("Wohnzimmer", "2", "switch", True, 18.2, 21.0),
    "e0a947": ("Büro", "2", "homematic", True, 21.4, 21.0),
}
BATH, KITCHEN, LIVING, OFFICE = ROOMS


def rounded(value, digits=4):
    if isinstance(value, float):
        return round(value, digits)
    if isinstance(value, dict):
        return {k: rounded(v, digits) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [rounded(v, digits) for v in value]
    return value


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class Simulation:
    def __init__(self, active):
        self.active = active
        self.clock = START
        self.states, self.calls, self.hw_off, self.shown = {}, [], {}, {}
        self.rooms = {k: [v[4], 0.0] for k, v in ROOMS.items()}
        self.controls = {k: ("heat", v[5]) for k, v in ROOMS.items()}

    @staticmethod
    def profile():
        p = layout.blank()
        p["outdoor"], p["flow"] = "sensor.outdoor", "sensor.flow"
        p["circuits"] = {
            "1": {"name": "East", "limit": 1},
            "2": {"name": "West", "limit": 2},
        }
        for key, (name, circuit, driver, extend, _, _) in ROOMS.items():
            p["rooms"][key] = dict(
                name=name,
                circuit=circuit,
                sensor="sensor." + key,
                valve="switch." + key,
                driver=driver,
                delay=180,
                extend=extend,
            )
        p["pumps"]["p"] = dict(
            kind="relay",
            name="Pump",
            entity="switch.pump",
            circuits=["1"],
            delay=180,
        )
        return layout.validate(p)

    def elapsed(self):
        return round(self.clock - START)

    def put(self, key, value, changed=None):
        old = self.states.get(key)
        if old and old["state"] == value and changed is None:
            changed = old["last_changed"]
        now = stamp(self.clock)
        self.states[key] = dict(
            state=value, attributes={}, last_changed=changed or now, last_updated=now
        )

    def service(self, name, data):
        self.calls.append([self.elapsed(), name, rounded(data)])
        key = data.get("entity_id")
        if name == "homematicip_local/switch_set_on_time":
            self.hw_off[key] = self.clock + data["on_time"]
        elif name == "switch/turn_on":
            self.put(key, "on")
        elif name == "switch/turn_off":
            self.put(key, "off")
            self.hw_off.pop(key, None)

    def snapshot(self):
        snap = {
            k: dict(v, attributes=dict(v["attributes"])) for k, v in self.states.items()
        }
        for key, (mode, target) in self.controls.items():
            snap["local." + key] = dict(state=mode, attributes={"temperature": target})
        return snap

    def physics(self, seconds):
        hours = seconds / 3600
        t = self.elapsed()
        outdoor = 2 + 4 * math.sin(2 * math.pi * t / 86400)
        for key, room in self.rooms.items():
            valve = self.states["switch." + key]["state"] == "on"
            room[1] += ((1.0 if valve else 0.0) - room[1]) * (
                1 - math.exp(-hours / 1.5)
            )
            room[0] += (0.9 * room[1] - 0.007 * (room[0] - outdoor)) * hours
        self.put("sensor.outdoor", f"{outdoor:.1f}")
        heating = any(self.states["switch." + k]["state"] == "on" for k in self.rooms)
        self.put("sensor.flow", "34.0" if heating else "29.0")
        for key, room in self.rooms.items():
            sensor = "sensor." + key
            if (key == LIVING and 8 * HOUR <= t < 10 * HOUR) or (
                key == OFFICE and 20 * HOUR <= t < 22 * HOUR
            ):
                self.put(sensor, "unavailable")
                continue
            value = f"{room[0]:.1f}"
            last = self.shown.get(key)
            # Sensors report on change and at least every 10 minutes.
            if last is None or value != last[0] or self.clock - last[1] >= 600:
                self.shown[key] = (value, self.clock)
                old = self.states.get(sensor)
                fresh = last is None or last[0] != value or old["state"] != value
                now = stamp(self.clock)
                self.states[sensor] = dict(
                    state=value,
                    attributes={},
                    last_changed=now if fresh else old["last_changed"],
                    last_updated=now,
                )

    def events(self):
        t = self.elapsed()
        changes = {
            4 * HOUR: (KITCHEN, ("heat", 20.0)),
            6 * HOUR: (BATH, ("off", 21.5)),
            7 * HOUR: (BATH, ("heat", 21.5)),
            15 * HOUR: (OFFICE, ("heat", 23.0)),
        }
        if t in changes:
            key, control = changes[t]
            self.controls[key] = control
        for key, off_at in list(self.hw_off.items()):
            if self.clock >= off_at and self.states[key]["state"] == "on":
                self.put(key, "off")
                self.hw_off.pop(key)
        # A valve that drops back to OFF (exercises "ON not confirmed").
        if (
            12 * HOUR <= t < 12 * HOUR + 120
            and self.states["switch." + KITCHEN]["state"] == "on"
        ):
            self.put("switch." + KITCHEN, "off")

    def run(self):
        cfg = self.profile()
        sim = self

        def now_local(component):
            return datetime.fromtimestamp(sim.clock, component.host.zone)

        with (
            tempfile.TemporaryDirectory() as root,
            patch("time.time", lambda: sim.clock),
            patch("time.monotonic", lambda: sim.clock),
            patch.object(engine.Component, "datetime", now_local),
            patch.object(engine.LOG, "disabled", True),
        ):
            for key in self.rooms:
                self.put("switch." + key, "off", changed=stamp(self.clock - HOUR))
            self.put("switch.pump", "off")
            self.physics(0)
            plants = [
                plant_module.Plant(
                    cfg, self.active, "Europe/Vienna", self.service, root
                ),
                plant_module.Plant(
                    cfg, self.active, "Europe/Vienna", self.service, root, "p"
                ),
            ]
            for plant in plants:
                plant.start(self.snapshot())
            decisions, last = [], {}
            for _ in range(24 * 120):
                self.clock += 30
                self.events()
                self.physics(30)
                for plant in plants:
                    plant.update(self.snapshot())
                    for key, report in plant.report().items():
                        if key.startswith("room_"):
                            row = [
                                report["decision"],
                                report["requested_seconds"],
                                report["reason"],
                            ]
                        else:
                            row = [report.get("target"), report.get("n_open")]
                        if last.get(key) != row:
                            last[key] = row
                            decisions.append([self.elapsed(), key, *row])
            for plant in plants:
                plant.close()
            models, history = {}, {}
            for key, room in cfg["rooms"].items():
                folder = plant_module.room_store(Path(root), key, room)
                model = json.loads((folder / "model.json").read_text(encoding="utf-8"))
                thermal = model["thermal_predictor"]
                models[key] = {
                    f: rounded(thermal[f], 6)
                    for f in (
                        "gain",
                        "loss",
                        "bias",
                        "tau_index",
                        "validated",
                        "validation_rmse",
                        "validation_3h_rmse",
                    )
                }
                path = folder / "history.jsonl"
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                digest = hashlib.sha256(
                    json.dumps(rounded(rows), sort_keys=True).encode()
                ).hexdigest()
                history[key] = {"rows": len(rows), "sha256": digest}
        return dict(
            calls=self.calls, decisions=decisions, models=models, history=history
        )


def dump(summary):
    """JSON with one list entry per line, so reference diffs stay readable."""
    parts = []
    for key, value in summary.items():
        if isinstance(value, list) and value:
            items = ",\n".join(
                "  " + json.dumps(v, ensure_ascii=False, sort_keys=True) for v in value
            )
            text = "[\n" + items + "\n ]"
        else:
            text = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)
        parts.append(f" {json.dumps(key)}: {text}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def reference(active):
    return REFERENCE / ("active.json" if active else "observation.json")


def first_difference(actual, expected):
    if isinstance(actual, list) and isinstance(expected, list):
        for i, (a, e) in enumerate(zip(actual, expected)):
            if a != e:
                return f"entry {i}: {a} != expected {e}"
        return f"{len(actual)} entries != expected {len(expected)}"
    return f"{actual} != expected {expected}"


class SimulationTests(unittest.TestCase):
    def check(self, active):
        expected = json.loads(reference(active).read_text(encoding="utf-8"))
        actual = json.loads(dump(Simulation(active).run()))
        for key in expected:
            if actual[key] != expected[key]:
                self.fail(
                    f"Simulated {key} changed, "
                    f"{first_difference(actual[key], expected[key])}. "
                    "If intended, run python tests/test_simulation.py --update "
                    "and review the diff."
                )

    def test_active_control(self):
        self.check(True)

    def test_observation_mode(self):
        self.check(False)


if __name__ == "__main__":
    if "--update" in sys.argv:
        REFERENCE.mkdir(exist_ok=True)
        for active in (True, False):
            reference(active).write_text(
                dump(Simulation(active).run()), encoding="utf-8"
            )
            print("updated", reference(active))
    else:
        unittest.main()
