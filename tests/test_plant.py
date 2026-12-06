"""Run with python -m unittest discover -s tests. All switches and clocks are simulated."""

import copy
from datetime import datetime, timezone
import importlib
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
# The standalone engine can run without booting Home Assistant.
PKG = "fbh_test_engine"
pkg = types.ModuleType(PKG)
pkg.__path__ = [str(ROOT / "custom_components" / "heizkreispilot")]
sys.modules[PKG] = pkg
layout = importlib.import_module(PKG + ".layout")
Plant = importlib.import_module(PKG + ".plant").Plant


def profile():
    p = layout.blank()
    p["circuits"] = {
        "1": {"name": "East", "limit": 1},
        "2": {"name": "West", "limit": 2},
    }
    for key, circuit, driver in (
        ("a", "1", "homematic"),
        ("b", "1", "switch"),
        ("c", "2", "switch"),
    ):
        p["rooms"][key] = dict(
            name=key,
            circuit=circuit,
            sensor="sensor." + key,
            valve="switch." + key,
            driver=driver,
            delay=180,
        )
    p["pumps"]["p"] = dict(
        kind="relay", name="Pump", entity="switch.pump", circuits=["1"], delay=180
    )
    return layout.validate(p)


class SystemTests(unittest.TestCase):
    def setUp(self):
        self.now = 1796475600.0
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for func in ["time.time", "time.monotonic"]:
            mock = patch(func, side_effect=lambda: self.now)
            mock.start()
            self.addCleanup(mock.stop)
        self.cfg = profile()
        self.calls = []
        self.states = {}
        for k, r in self.cfg["rooms"].items():
            self.state(r["sensor"], "18.5")
            self.state("local." + k, "heat", {"temperature": 22})
            self.state(r["valve"], "off")
        self.state("switch.pump", "off")

    def state(self, key, value, attrs=None, age=900):
        stamp = datetime.fromtimestamp(self.now - age, timezone.utc).isoformat()
        self.states[key] = dict(
            state=value, attributes=attrs or {}, last_changed=stamp, last_updated=stamp
        )

    def start(self, active=True, pump=None):
        def service(name, data):
            self.calls.append((name, data.copy()))

        plant = Plant(self.cfg, active, "UTC", service, self.temp.name, pump)
        plant.start(copy.deepcopy(self.states))
        return plant

    def test_preview_reads_real_states_and_sends_no_commands(self):
        self.state("switch.a", "on")
        plant = self.start(False)
        for t in (2, 30, 300, 1200):
            self.now += t
            plant.update(copy.deepcopy(self.states))
        self.assertIn(plant.report()["room_b"]["decision"], {"heat", "wait"})
        self.assertIsNotNone(plant.report()["room_b"]["predicted_min"])
        self.assertEqual(self.calls, [])

    def test_hardware_timer_before_on_and_capacity_is_reserved(self):
        plant = self.start()
        m = plant.components["fbh_manager"]
        for valve in ("switch.a", "switch.b"):
            m.request_heat(1, valve, 900, 2 if valve == "switch.a" else 1)
        m._dispatch({})
        self.now += 4
        m._dispatch({})
        self.assertEqual(
            [x[0] for x in self.calls],
            ["homematicip_local/switch_set_on_time", "switch/turn_on"],
        )
        self.assertEqual(self.calls[0][1]["on_time"], 1008)
        m.request_heat(1, "switch.a", 0, 0, force_off=True)
        self.assertEqual(self.calls[-1][0], "switch/turn_off")

    def test_failed_hardware_timer_never_starts_valve(self):
        plant = self.start()

        def fail(name, data):
            self.calls.append(name)
            if "on_time" in name:
                raise RuntimeError("timer unavailable")

        plant.service = fail
        m = plant.components["fbh_manager"]
        m.request_heat(1, "switch.a", 900, 1)
        m._dispatch({})
        self.assertNotIn("switch/turn_on", self.calls)

    def test_unknown_valve_reserves_space_only_in_its_circuit(self):
        self.state("switch.a", "unavailable")
        m = self.start().components["fbh_manager"]
        m.request_heat(1, "switch.b", 900, 3)
        m.request_heat(2, "switch.c", 900, 1)
        m._dispatch({})
        self.assertEqual(self.calls, [("switch/turn_on", {"entity_id": "switch.c"})])

    def test_replanning_a_running_pulse_requests_no_second_one(self):
        plant = self.start()
        m = plant.components["fbh_manager"]
        m.request_heat(2, "switch.c", 900, 1)
        m._dispatch({})
        self.state("switch.c", "on", age=0)
        plant.states = copy.deepcopy(self.states)
        for _ in range(3):
            self.now += 300
            m.request_heat(2, "switch.c", 900, 1)
            self.assertEqual(m.requests["switch.c"]["credit"], 0)
            m._dispatch({})
        self.assertEqual(
            [x[0] for x in self.calls if x[0].startswith("switch/")],
            ["switch/turn_on"],
        )

    def test_software_pulse_ends_without_hardware_timer(self):
        plant = self.start()
        m = plant.components["fbh_manager"]
        m.request_heat(2, "switch.c", 900, 1)
        m._dispatch({})
        self.state("switch.c", "on", age=0)
        plant.states = copy.deepcopy(self.states)
        self.now += 1010
        m._dispatch({})
        self.assertEqual(
            [x[0] for x in self.calls if x[0].startswith("switch/")],
            ["switch/turn_on", "switch/turn_off"],
        )

    def test_pump_uses_assigned_valves_delay_and_feedback(self):
        self.state("switch.c", "on")
        self.state("switch.b", "on", age=170)
        plant = self.start(pump="p")
        pump = plant.pump
        pump._check({})
        self.assertEqual(self.calls, [])
        self.now += 11
        pump._check({})
        self.assertEqual(
            self.calls[-1], ("switch/turn_on", {"entity_id": "switch.pump"})
        )
        self.state("switch.pump", "on")
        self.state("switch.b", "off")
        plant.states = copy.deepcopy(self.states)
        pump._check({})
        self.assertEqual(self.calls[-1][0], "switch/turn_off")

    def test_pressure_mode_readback_and_night_limit(self):
        self.cfg["pumps"]["p"] = dict(
            kind="pressure",
            name="P",
            entity="number.head",
            circuits=["1"],
            mode="select.mode",
            control="sensor.control",
            mode_value="normal",
            control_value="constant",
            delay=180,
            head_min=2,
            head_max=5,
            night_head_max=2.5,
            head_per_valve=0.3,
            night_start="21:30",
            night_end="05:00",
        )
        self.state("switch.a", "on")
        self.state("number.head", "4")
        self.state("select.mode", "normal")
        self.state("sensor.control", "other")
        p = self.start(pump="p").pump
        with patch.object(p, "_night", return_value=True):
            p._tick({})
            self.assertEqual(self.calls, [])
            self.state("sensor.control", "constant")
            p.host.states = copy.deepcopy(self.states)
            p._tick({})
            self.assertTrue(p._verify)
            self.assertLessEqual(self.calls[-1][1]["value"], 2.5)
            self.state("number.head", str(self.calls[-1][1]["value"]))
            p.host.states = copy.deepcopy(self.states)
            p._tick({})
            self.assertIsNone(p._verify)

    def test_alarms_name_the_room_and_pump(self):
        self.cfg["rooms"]["a"]["name"] = "Bad"
        m = self.start().components["fbh_manager"]
        m._on_fail["switch.a"] = 3
        m._valve_alarms(self.now)
        self.assertIn(
            "Heizungsaktor Bad (switch.a) schaltet nicht ein",
            self.calls[-1][1]["message"],
        )
        self.assertEqual(self.calls[-1][1]["notification_id"], "fbh_valve_a")

        self.cfg["pumps"]["p"] = dict(
            kind="pressure",
            name="Erdgeschoss",
            entity="number.head",
            circuits=["1"],
            mode="select.mode",
            control="sensor.control",
            delay=180,
        )
        self.state("select.mode", "unavailable")
        p = self.start(pump="p").pump
        p._tick({})
        self.now += 1800
        p._tick({})
        self.assertTrue(
            self.calls[-1][1]["message"].startswith(
                "Pumpe Erdgeschoss ist seit über 30 min nicht erreichbar"
            )
        )

    def test_model_does_not_train_on_invalid_reading(self):
        plant = self.start(False)
        model = plant.rooms["a"]._thermal
        bias = model.disturbance
        model.observe(19.2, self.now + 300, valid=False)
        self.assertEqual(model.disturbance, bias)
        self.assertFalse(model.window_valid)

    def test_duplicate_outputs_and_dangling_circuits_rejected(self):
        for group, key, field, value in (
            ("pumps", "p", "entity", "switch.a"),
            ("rooms", "c", "valve", "switch.a"),
            ("rooms", "c", "circuit", "8"),
        ):
            p = copy.deepcopy(self.cfg)
            p[group][key][field] = value
            with self.assertRaises(ValueError):
                layout.validate(p)

    def test_profile_time_windows_override_and_program(self):
        window = {
            "days": ["mon", "fri"],
            "start": "22:00",
            "end": "06:00",
            "temperature": 19,
        }
        rule = {
            "name": "Bad",
            "target": "climate.bad",
            "home": 21,
            "slots": [window],
            "override_minutes": 90,
            "device_program": "force_manual",
        }
        self.cfg["comfort"] = {"bad": rule}
        self.cfg["rooms"]["a"]["setpoint"] = 21.5
        layout.validate(self.cfg)
        for change, error in (
            ({"schedule": "schedule.bad", "scheduled": 22}, "slots_or_schedule"),
            ({"slots": [dict(window, days=[])]}, "invalid_days"),
            ({"slots": [dict(window, days=["mon", "mon"])]}, "invalid_days"),
            ({"slots": [dict(window, end="22:00")]}, "invalid_time"),
            ({"slots": [dict(window, start="7:00")]}, "invalid_time"),
            ({"slots": [dict(window, temperature=40)]}, "numeric_range"),
            ({"slots": [dict(window, extra=1)]}, "invalid_profile"),
            ({"slots": []}, "invalid_profile"),
            ({"override_minutes": 1.5}, "whole_number"),
            ({"device_program": "always"}, "invalid_profile"),
            ({"reference": "climate.old", "slots": [window]}, "conflicting_profile"),
        ):
            p = copy.deepcopy(self.cfg)
            p["comfort"]["bad"].update(change)
            if "reference" in change:
                p["comfort"]["bad"].pop("override_minutes")  # rules alone also conflict
            with self.assertRaisesRegex(ValueError, error):
                layout.validate(p)

    def test_arbitrary_number_of_circuits_and_rooms(self):
        p = layout.blank()
        for i in range(1, 41):
            key = str(i)
            p["circuits"][key] = dict(name=key, limit=1)
            p["rooms"][key] = dict(
                name=key,
                circuit=key,
                sensor="sensor.t" + key,
                valve="switch.v" + key,
                driver="switch",
                delay=180,
            )
        self.assertEqual(len(layout.validate(p)["circuits"]), 40)
