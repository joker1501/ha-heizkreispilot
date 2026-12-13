"""Run with python -m unittest discover -s tests. All switches and clocks are simulated."""

import copy
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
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
thermostat = importlib.import_module(PKG + ".thermostat")
engine = importlib.import_module(PKG + ".engine")
dashboard = importlib.import_module(PKG + ".dashboard")
DAY = 86400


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
        # Periodic timers start relative to the component clock.
        clock = patch.object(
            engine.Component,
            "datetime",
            lambda component: datetime.fromtimestamp(self.now, component.host.zone),
        )
        clock.start()
        self.addCleanup(clock.stop)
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
            # Reachable: an alarm from before the start is cleared, nothing is written.
            self.assertEqual(
                self.calls,
                [
                    (
                        "persistent_notification/dismiss",
                        {"notification_id": "fbh_pumpe_unreachable"},
                    )
                ],
            )
            self.state("sensor.control", "constant")
            p.host.states = copy.deepcopy(self.states)
            p._tick({})
            self.assertTrue(p._verify)
            self.assertLessEqual(self.calls[-1][1]["value"], 2.5)
            self.state("number.head", str(self.calls[-1][1]["value"]))
            p.host.states = copy.deepcopy(self.states)
            p._tick({})
            self.assertIsNone(p._verify)
            # After a restart the pump already holds the setpoint: no write is
            # needed, so an earlier write alarm is over as well.
            self.calls.clear()
            again = self.start(pump="p").pump
            with patch.object(again, "_night", return_value=True):
                again._tick({})
            self.assertEqual(
                sorted(d["notification_id"] for _, d in self.calls),
                ["fbh_pumpe_unreachable", "fbh_pumpe_write"],
            )

    def test_pump_setpoint_follows_from_the_chosen_difference(self):
        pump = dict(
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
        self.state("switch.b", "on")  # two open valves: 2.6 m wanted
        self.state("number.head", "2.9")
        self.state("select.mode", "normal")
        self.state("sensor.control", "constant")

        def start(**settings):
            self.cfg["pumps"]["p"] = dict(pump, **settings)
            layout.validate(self.cfg)
            self.calls.clear()
            controller = self.start(pump="p").pump
            night = patch.object(controller, "_night", return_value=False)
            night.start()
            self.addCleanup(night.stop)
            return controller

        def tick(controller, seconds=0):
            self.now += seconds
            controller.host.states = copy.deepcopy(self.states)
            controller._tick({})
            return [d["value"] for n, d in self.calls if n == "number/set_value"]

        # 0.3 m apart is one valve: written by default, not with a wider setting.
        self.assertEqual(tick(start()), [2.6])
        self.assertEqual(tick(start(deadband=0.55)), [])
        with self.assertRaises(ValueError):
            start(deadband=0.05)

        # A closing valve lowers at once whatever the setting, so the circuits
        # still open do not get its share of the head. Valves closing within
        # a minute share one write.
        self.state("number.head", "2.6")
        controller = start(deadband=0.55)
        self.assertEqual(tick(controller), [])
        self.state("switch.b", "off", age=0)
        self.assertEqual(tick(controller, 5), [])
        self.state("switch.a", "off", age=0)
        self.assertEqual(tick(controller, 20), [])
        self.assertEqual(tick(controller, 40), [2.0])
        self.state("number.head", "2.0")
        # Raising keeps the setting and the pause after a write.
        self.state("switch.a", "on", age=0)
        self.state("switch.b", "on", age=0)
        self.assertEqual(tick(controller, 200), [2.0])  # open, but written 200 s ago
        self.assertEqual(tick(controller, 120), [2.0, 2.6])
        self.state("number.head", "2.6")
        self.state("switch.b", "off", age=0)
        self.assertEqual(tick(controller, 5), [2.0, 2.6])
        self.assertEqual(tick(controller, 61), [2.0, 2.6, 2.3])

    def test_card_shows_every_room_with_what_exists(self):
        self.cfg["comfort"] = {
            "x": {"name": "a", "target": "climate.a", "home": 21},
            "y": {"name": "Bath radiator", "target": "climate.trv", "home": 22},
        }
        self.cfg["outdoor"] = "sensor.outdoor"
        own = {
            ("decision", "a"): "sensor.a_control",
            ("phase", "x"): "sensor.a_reason",
            ("target", "x"): "sensor.a_target",
            ("pump", "p"): "sensor.pump_target",
            ("problem", None): "binary_sensor.fault",
        }

        def find(kind, key=None):
            return own.get((kind, key))

        shown = dashboard.describe(self.cfg, find, {"climate.a": "a"}, True)
        rooms = {room["id"]: room for room in shown["rooms"]}
        self.assertEqual(list(rooms), ["room_a", "room_b", "room_c", "rule_y"])
        # A room with rules carries them and the sensors that tell its state.
        a = rooms["room_a"]
        self.assertEqual(
            (a["kind"], a["circuit"], a["climate"], a["decision"], a["rule"]),
            ("floor", "1", "climate.a", "sensor.a_control", "x"),
        )
        self.assertEqual(
            (a["phase"], a["target"]), ("sensor.a_reason", "sensor.a_target")
        )
        self.assertEqual(a["settings"]["home"], 21)
        # Room b has neither thermostat entity nor rules yet.
        b = rooms["room_b"]
        self.assertEqual((b["climate"], b["rule"], b["settings"]), (None, None, None))
        # A thermostat of its own is a radiator, not a second tile of room a.
        y = rooms["rule_y"]
        self.assertEqual((y["kind"], y["climate"]), ("radiator", "climate.trv"))
        (pump,) = shown["pumps"]
        self.assertEqual(
            (pump["key"], pump["status"], pump["valves"]),
            ("p", "sensor.pump_target", ["switch.a", "switch.b"]),
        )
        self.assertEqual(shown["circuits"], {"1": "East", "2": "West"})
        self.assertEqual(
            (shown["active"], shown["problem"], shown["outdoor"], shown["setback"]),
            (True, "binary_sensor.fault", "sensor.outdoor", None),
        )
        (view,) = dashboard.template("de-AT")["views"]
        self.assertEqual((view["title"], view["type"]), ("Heizung", "panel"))
        self.assertEqual(view["cards"], [{"type": "custom:heizkreispilot-card"}])

    def test_card_changes_keep_the_installation_valid(self):
        rule = {"name": "a", "target": "climate.a", "home": 21}
        self.cfg["comfort"] = {"x": rule}
        slots = [
            {
                "days": ["sat", "mon"],
                "start": "06:00",
                "end": "08:00",
                "temperature": 23,
            }
        ]
        dashboard.change_rule(
            rule,
            {
                "home": 22.5,
                "people": ["person.a"],
                "away": 19,
                "delay": 0,
                "slots": slots,
                "windows": ["binary_sensor.w"],
                "window_temp": 14,
                "window_minutes": 0,
                "boost_temp": 25,
                "boost_minutes": 45.0,
                "override_minutes": 60,
            },
        )
        layout.validate(self.cfg)
        # A waiting time of 0 is a value; days come in the order of the week.
        self.assertEqual((rule["delay"], rule["window_minutes"]), (0, 0))
        self.assertEqual(rule["slots"][0]["days"], ["mon", "sat"])
        self.assertIs(type(rule["boost_minutes"]), int)
        # Emptied rules go, and what only belongs to them goes along.
        dashboard.change_rule(
            rule, {"people": [], "windows": None, "slots": [], "override_minutes": 0}
        )
        self.assertEqual(
            rule,
            {
                "name": "a",
                "target": "climate.a",
                "home": 22.5,
                "boost_temp": 25,
                "boost_minutes": 45,
            },
        )
        layout.validate(self.cfg)
        # Bindings and unknown fields are not the card's to change.
        for patch_ in ({"target": "climate.b"}, {"radiator": {}}):
            with self.assertRaisesRegex(ValueError, "invalid_profile"):
                dashboard.change_rule(dict(rule), patch_)
        # A boost trigger brings the values it needs and leaves them behind.
        plain = {"name": "b", "target": "climate.b", "home": 34}
        self.cfg["comfort"] = {"x": plain}
        dashboard.change_rule(plain, {"boost": "input_boolean.party"})
        layout.validate(self.cfg)
        self.assertEqual((plain["boost_temp"], plain["boost_minutes"]), (35, 60))
        dashboard.change_rule(rule, {"boost": "switch.fan"})
        self.assertEqual((rule["boost_temp"], rule["boost_minutes"]), (25, 45))
        dashboard.change_rule(rule, {"boost": None})
        self.assertNotIn("boost", rule)
        self.assertEqual(rule["boost_minutes"], 45)
        self.cfg["comfort"] = {
            "x": dashboard.change_rule(dict(rule), {"boost": "sensor.x"})
        }
        with self.assertRaisesRegex(ValueError, "invalid_entity"):
            layout.validate(self.cfg)
        # The device that brings comfort: its temperature and, if wanted, a time.
        cinema = {"device": "media_player.beamer", "device_temp": 24.5}
        dashboard.change_rule(rule, cinema)
        self.cfg["comfort"] = {"x": rule}
        layout.validate(self.cfg)
        dashboard.change_rule(rule, {"device_start": "22:00", "device_end": "01:00"})
        layout.validate(self.cfg)
        self.assertEqual(rule["device_end"], "01:00")
        for wrong, code in (
            ({"device_temp": 40}, "numeric_range"),
            ({"device_temp": None}, "numeric_range"),
            ({"device_end": None}, "invalid_time"),
            ({"device_start": None}, "invalid_time"),
            ({"device_start": "22:00", "device_end": "22:00"}, "invalid_time"),
            ({"device_start": "8:00"}, "invalid_time"),
            ({"device": "climate.beamer"}, "invalid_entity"),
            ({"device": "sensor.power"}, "invalid_entity"),
        ):
            self.cfg["comfort"] = {"x": dashboard.change_rule(dict(rule), wrong)}
            with self.assertRaisesRegex(ValueError, code):
                layout.validate(self.cfg)
        # Without a time the device counts all day; without a device all goes.
        timeless = dashboard.change_rule(
            dict(rule), {"device_start": None, "device_end": None}
        )
        self.assertEqual(timeless["device_temp"], 24.5)
        self.assertNotIn("device_start", timeless)
        dashboard.change_rule(rule, {"device": None})
        self.assertFalse([field for field in rule if field.startswith("device")])
        self.cfg["comfort"] = {"x": rule}
        layout.validate(self.cfg)
        with self.assertRaisesRegex(ValueError, "conflicting_profile"):
            dashboard.change_rule({**rule, "reference": "climate.b"}, {"home": 20})
        for wrong in ({"home": None}, {"home": 40}, {"boost_minutes": 500}):
            self.cfg["comfort"] = {"x": dashboard.change_rule(dict(rule), wrong)}
            with self.assertRaisesRegex(ValueError, "numeric_range"):
                layout.validate(self.cfg)
        self.cfg["comfort"] = {"x": rule}

        dashboard.change_setback(
            self.cfg, {"start": "22:00", "end": "06:00", "delta": 1}
        )
        self.assertEqual(layout.validate(self.cfg)["setback"]["delta"], 1)
        dashboard.change_setback(
            self.cfg, {"start": "22:00", "end": "06:00", "delta": 0}
        )
        self.assertNotIn("setback", self.cfg)
        with self.assertRaisesRegex(ValueError, "invalid_profile"):
            dashboard.change_pump(self.cfg["pumps"]["p"], {"head_min": 2})  # a relay
        pump = {"kind": "pressure", "head_min": 2.0, "entity": "number.head"}
        dashboard.change_pump(pump, {"head_min": 2.2, "deadband": 0.4})
        self.assertEqual((pump["head_min"], pump["deadband"]), (2.2, 0.4))
        with self.assertRaisesRegex(ValueError, "invalid_profile"):
            dashboard.change_pump(pump, {"entity": "number.other"})

    def test_pump_bridges_a_handover_but_never_starts_on_it(self):
        self.state("switch.a", "on")
        self.state("switch.pump", "on")
        plant = self.start(pump="p")
        pump = plant.pump
        pump._check({})
        self.assertEqual(self.calls, [])
        # The open valve loses power while the next one has just been switched on.
        self.state("switch.a", "off", age=0)
        self.state("switch.b", "on", age=0)
        plant.states = copy.deepcopy(self.states)
        self.now += 60
        pump._check({})
        self.assertEqual(self.calls, [])
        self.assertTrue(pump.summary["bridging"])
        # It lasts until the new valve counts as open.
        self.now += 130
        pump._check({})
        self.assertEqual(self.calls, [])
        self.assertEqual((pump.summary["n_open"], pump.summary["bridging"]), (1, False))
        # A valve that follows late finds the old one closed: the pump stops.
        self.state("switch.b", "off", age=0)
        plant.states = copy.deepcopy(self.states)
        self.now += 120
        self.state("switch.a", "on", age=0)
        plant.states = copy.deepcopy(self.states)
        pump._check({})
        self.assertEqual(self.calls[-1][0], "switch/turn_off")
        self.state("switch.pump", "off")
        plant.states = copy.deepcopy(self.states)
        self.calls.clear()
        self.now += 31
        pump._check({})
        self.assertEqual(self.calls, [])

    def test_pressure_pump_waits_for_a_silent_valve_only_briefly(self):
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
            night_head_max=5,
            head_per_valve=0.3,
            night_start="21:30",
            night_end="05:00",
        )
        self.state("switch.a", "unavailable")
        self.state("number.head", "4")
        self.state("select.mode", "normal")
        self.state("sensor.control", "constant")
        p = self.start(pump="p").pump
        with patch.object(p, "_night", return_value=False):
            p._tick({})
            self.assertEqual(self.calls, [])
            self.assertIn("wartet", p.summary["decision"])
            self.now += 601
            p._tick({})
        self.assertEqual(self.calls[-1][0], "number/set_value")
        self.assertEqual(p.summary["n_silent"], 1)

    def changes(self, start, days, events):
        """Pattern fed with (hour, setpoint) changes on each of `days` days."""
        pattern = thermostat.SetpointPattern(ZoneInfo("UTC"), start)
        pattern.record(start, 23.0)
        for day in days:
            for hour, value in events:
                pattern.record(start + day * DAY + hour * 3600, value)
        return pattern

    def test_recurring_setpoint_change_is_expected(self):
        start = self.now - self.now % DAY
        pattern = self.changes(start, range(3), [(6, 24.0), (21, 23.0)])
        # A single change on the last day is no pattern.
        pattern.events.append((start + 2 * DAY + 14 * 3600, 24.0, 22.0))
        pattern.events.append((start + 2 * DAY + 15 * 3600, 22.0, 24.0))
        pattern.events.sort()
        morning, evening = start + 3 * DAY + 6 * 3600, start + 3 * DAY + 21 * 3600
        self.assertEqual(
            pattern.forecast(morning - 4 * 3600, 23.0, 6 * 3600), [(morning, 24.0)]
        )
        self.assertEqual(
            pattern.forecast(evening - 3600, 24.0, 6 * 3600), [(evening, 23.0)]
        )
        self.assertEqual(pattern.forecast(start + 3 * DAY + 13 * 3600, 24.0, 7200), [])
        # Someone chose another setpoint: the usual step no longer applies.
        self.assertEqual(pattern.forecast(evening - 3600, 21.0, 6 * 3600), [])
        # Two days are too few.
        short = self.changes(start, range(1), [(6, 24.0), (21, 23.0)])
        self.assertEqual(short.forecast(start + DAY + 2 * 3600, 23.0, 6 * 3600), [])
        # The pattern survives a restart; a long gap restarts the weekly rhythm.
        now = evening - 3600
        saved = pattern.snapshot(now)
        again = thermostat.SetpointPattern(ZoneInfo("UTC"), now + 60, saved)
        self.assertEqual(again.forecast(now + 60, 24.0, 6 * 3600), [(evening, 23.0)])
        late = thermostat.SetpointPattern(ZoneInfo("UTC"), now + 3 * DAY, saved)
        self.assertEqual(late.since, now + 3 * DAY)

    def test_weekday_pattern_is_not_expected_at_the_weekend(self):
        monday = self.now - self.now % DAY
        while datetime.fromtimestamp(monday, timezone.utc).weekday() != 0:
            monday += DAY
        weekdays = [d for d in range(13) if d % 7 < 5]
        pattern = self.changes(monday, weekdays, [(6, 24.0), (21, 23.0)])
        saturday, next_monday = monday + 12 * DAY, monday + 14 * DAY
        self.assertEqual(pattern.forecast(saturday + 2 * 3600, 23.0, 6 * 3600), [])
        self.assertEqual(
            pattern.forecast(next_monday + 2 * 3600, 23.0, 6 * 3600),
            [(next_monday + 6 * 3600, 24.0)],
        )
        # Switched off since Thursday: Friday morning is no longer expected.
        stopped = self.changes(monday, weekdays[:-2], [(6, 24.0), (21, 23.0)])
        friday = monday + 11 * DAY
        self.assertEqual(stopped.forecast(friday + 2 * 3600, 23.0, 6 * 3600), [])

    def restamp(self, plant=None):
        for key, item in self.states.items():
            self.state(key, item["state"], item["attributes"], age=60)
        if plant:
            plant.update(copy.deepcopy(self.states))

    def test_night_setback_lowers_target_and_is_planned_ahead(self):
        self.cfg["setback"] = {"start": "21:00", "end": "05:00", "delta": 1.0}
        self.cfg["rooms"]["b"]["lookahead"] = False
        layout.validate(self.cfg)
        midnight = self.now - self.now % DAY + DAY
        self.now = midnight + 19 * 3600
        self.restamp()
        plant = self.start(False)
        self.now += 3
        self.restamp(plant)
        report = plant.report()
        self.assertEqual(report["room_a"]["target"], 22.0)
        self.assertEqual(report["room_a"]["next_target"], 21.0)
        self.assertEqual(
            report["room_a"]["next_target_at"],
            datetime.fromtimestamp(midnight + 21 * 3600, timezone.utc).isoformat(
                timespec="minutes"
            ),
        )
        # Without lookahead the room follows the setback but does not plan it.
        self.assertEqual(report["room_b"]["target"], 22.0)
        self.assertIsNone(report["room_b"]["next_target"])
        for hour, target, following in ((22, 21.0, None), (27, 21.0, 22.0)):
            self.now = midnight + hour * 3600
            self.restamp(plant)
            self.now += 301
            self.restamp(plant)
            report = plant.report()
            self.assertEqual(report["room_a"]["target"], target)
            self.assertEqual(report["room_a"]["next_target"], following)
            self.assertEqual(report["room_b"]["target"], target)
        with self.assertRaises(ValueError):
            layout.validate(dict(self.cfg, setback={"start": "21:00", "end": "21:00"}))

    def test_room_heats_ahead_of_an_expected_rise(self):
        room = thermostat.ThermalPredictor(23.0, self.now)
        status = dict(
            window_seconds=1200,
            open_delay_eff=108,
            min_on=600,
            min_effective=480,
            min_off=300,
            active=False,
            remaining_on=0,
            on_age=0,
            available_in=0,
            last_start_window=-1,
            min_on_remaining=0,
            cancelled=False,
            request_ttl=1290,
        )
        args = (23.0, 23.0, 2.0, 34.0, self.now, status, 1080, 360)
        rise = [(self.now + 3600, 24.0)]
        self.assertLess(room.plan(*args)["predicted_max"], 23.2)
        ahead = room.plan(*args, changes=rise)
        self.assertGreater(ahead["effective_seconds"], 0)
        self.assertTrue(23.8 < ahead["predicted_max"] <= 24.1, ahead)
        # Before a setback: no pulse whose heat would only arrive afterwards.
        args = (23.9, 24.0, 2.0, 34.0, self.now, status, 1080, 360)
        self.assertGreater(room.plan(*args)["effective_seconds"], 0)
        drop = [(self.now + 900, 23.0)]
        self.assertEqual(room.plan(*args, changes=drop)["effective_seconds"], 0)

    def run_plant(self, plant, seconds, hook=None):
        """Advance in 30 s steps with switches that follow their commands."""
        timers = {}

        def service(name, data):
            self.calls.append((name, data.copy()))
            key = data.get("entity_id")
            if name.endswith("switch_set_on_time"):
                timers[key] = self.now + data["on_time"]
            elif name == "switch/turn_on" and self.states[key]["state"] != "on":
                self.state(key, "on", age=0)
            elif name == "switch/turn_off":
                self.state(key, "off", age=0)
                timers.pop(key, None)

        plant.service = service
        for _ in range(seconds // 30):
            self.now += 30
            for key, off_at in list(timers.items()):
                if self.now >= off_at:
                    self.state(key, "off", age=0)
                    del timers[key]
            for room in self.cfg["rooms"].values():
                value = self.states[room["sensor"]]["state"]
                self.state(room["sensor"], value, age=0)
            if hook:
                hook()
            plant.update(copy.deepcopy(self.states))

    def test_room_far_below_setpoint_heats_without_pause_unless_another_waits(self):
        plant = self.start()
        self.run_plant(plant, 3600)

        def count(name, valve):
            return sum(
                1 for n, d in self.calls if n == name and d.get("entity_id") == valve
            )

        # Room c has its manifold to itself: one opening, kept open.
        self.assertEqual(count("switch/turn_off", "switch.c"), 0)
        self.assertEqual(plant.report()["room_c"]["decision"], "extend")
        # Rooms a and b share one place: both get their turn.
        self.assertGreaterEqual(count("switch/turn_on", "switch.a"), 1)
        self.assertGreaterEqual(count("switch/turn_on", "switch.b"), 1)
        timer = "homematicip_local/switch_set_on_time"
        self.assertEqual(count(timer, "switch.a"), count("switch/turn_on", "switch.a"))
        # Room b is warm now, so room a may keep its valve open.
        self.state("sensor.b", "22.0", age=0)
        self.calls.clear()
        self.run_plant(plant, 5400)
        self.assertGreater(
            count(timer, "switch.a"), count("switch/turn_off", "switch.a") + 1
        )
        self.assertEqual(plant.report()["room_a"]["decision"], "extend")

    def two_loops(self, limit=2):
        """Room c gets a second loop; room d shares its manifold."""
        self.cfg["circuits"]["2"]["limit"] = limit
        self.cfg["rooms"]["c"]["more_valves"] = ["switch.c2"]
        self.cfg["rooms"]["d"] = dict(self.cfg["rooms"]["c"], name="d")
        self.cfg["rooms"]["d"].update(sensor="sensor.d", valve="switch.d")
        del self.cfg["rooms"]["d"]["more_valves"]
        self.cfg = layout.validate(self.cfg)
        self.state("sensor.d", "18.5")
        self.state("local.d", "heat", {"temperature": 22})
        for valve in ("switch.c2", "switch.d"):
            self.state(valve, "off")

    def switched(self, name="switch/turn_on"):
        return [d["entity_id"] for n, d in self.calls if n == name]

    def test_valves_of_one_room_switch_together_and_each_takes_a_place(self):
        self.two_loops()
        self.assertEqual(
            layout.valves_for(self.cfg, {"circuits": ["2"]}),
            ["switch.c", "switch.c2", "switch.d"],
        )
        self.assertIn("switch.c2", layout.input_ids(self.cfg))
        plant = self.start()
        m = plant.components["fbh_manager"]
        self.assertEqual(plant.drivers["switch.c2"], "switch")
        m.request_heat(2, "switch.c", 900, 2)
        m.request_heat(2, "switch.d", 900, 1)
        m._dispatch({})
        self.assertEqual(self.switched(), ["switch.c", "switch.c2"])
        for valve in ("switch.c", "switch.c2"):
            self.state(valve, "on", age=0)
        plant.states = copy.deepcopy(self.states)
        # Both places of the manifold are taken: room d waits.
        self.now += 10
        m._dispatch({})
        self.assertEqual(self.switched(), ["switch.c", "switch.c2"])
        self.assertTrue(m.get_heat_status("switch.d")["available_in"] > 0)
        # The software pulse ends for both valves.
        self.now += 1010
        m._dispatch({})
        self.assertEqual(self.switched("switch/turn_off"), ["switch.c", "switch.c2"])
        # One valve still open keeps the room on and its places taken.
        self.state("switch.c", "off", age=0)
        plant.states = copy.deepcopy(self.states)
        self.now += 10
        m.request_heat(2, "switch.d", 900, 1)
        m._dispatch({})
        self.assertEqual(m._state["switch.c"], "on")
        self.assertEqual(plant.report()["room_c"]["valve_feedback"], "on")
        self.assertNotIn("switch.d", self.switched())
        self.state("switch.c2", "off", age=0)
        plant.states = copy.deepcopy(self.states)
        self.now += 10
        m.request_heat(2, "switch.d", 900, 1)
        m._dispatch({})
        self.assertEqual(m._state["switch.c"], "off")
        self.assertEqual(self.switched()[-1], "switch.d")

    def test_every_valve_of_a_room_gets_its_hardware_timer(self):
        self.cfg["circuits"]["1"]["limit"] = 2
        self.cfg["rooms"]["a"]["more_valves"] = ["switch.a2"]
        self.cfg = layout.validate(self.cfg)
        self.state("switch.a2", "off")
        m = self.start().components["fbh_manager"]
        m.request_heat(1, "switch.a", 900, 1)
        m._dispatch({})
        timer = "homematicip_local/switch_set_on_time"
        self.assertEqual(
            [(n, d["entity_id"]) for n, d in self.calls],
            [
                (timer, "switch.a"),
                ("switch/turn_on", "switch.a"),
                (timer, "switch.a2"),
                ("switch/turn_on", "switch.a2"),
            ],
        )
        self.assertEqual(
            {d.get("on_time") for n, d in self.calls if n == timer}, {1008}
        )

    def test_room_with_two_valves_needs_two_places_and_is_not_starved(self):
        self.two_loops()
        plant = self.start()
        m = plant.components["fbh_manager"]
        # Room d runs: one place is left, too few for room c.
        m.request_heat(2, "switch.d", 900, 1)
        m._dispatch({})
        self.state("switch.d", "on", age=0)
        plant.states = copy.deepcopy(self.states)
        self.now += 10
        m.request_heat(2, "switch.c", 900, 5)
        m._dispatch({})
        self.assertEqual(self.switched(), ["switch.d"])
        status = m.get_heat_status("switch.c")
        self.assertGreater(status["available_in"], 600)
        # Room d sees that another room waits for places.
        m.note_need("switch.c", True, 600)
        self.assertTrue(m.get_heat_status("switch.d")["contended"])
        # A third room of the manifold would fit. Once room c has waited a
        # window it ranks first, so the free place is kept for it.
        self.cfg["rooms"]["e"] = dict(self.cfg["rooms"]["d"], name="e")
        m.valve_circuits["switch.e"] = "2"
        m.all_valves.append("switch.e")
        m.members["switch.e"] = ["switch.e"]
        m.owner["switch.e"] = "switch.e"
        self.state("switch.e", "off")
        plant.states = copy.deepcopy(self.states)
        m._refresh_valve("switch.e", self.now)
        m._changed["switch.e"] = self.now - 900
        m.request_heat(2, "switch.e", 900, 1)
        m.requests["switch.c"]["waiting"] = self.now - 1300
        m._dispatch({})
        self.assertEqual(self.switched(), ["switch.d"])
        # A room that ranks higher still goes first.
        m.request_heat(2, "switch.e", 900, 9)
        m._dispatch({})
        self.assertEqual(self.switched(), ["switch.d", "switch.e"])

    def test_alarm_names_the_valve_of_a_room_that_does_not_follow(self):
        self.two_loops()
        self.cfg["rooms"]["c"]["name"] = "Wohnzimmer"
        plant = self.start()
        m = plant.components["fbh_manager"]
        for attempt in range(3):
            m.request_heat(2, "switch.c", 900, 1)
            m._dispatch({})
            self.assertEqual(self.switched()[-2:], ["switch.c", "switch.c2"])
            # Only the first valve answers.
            self.state("switch.c", "on", age=0)
            plant.states = copy.deepcopy(self.states)
            for _ in range(3):
                self.now += 30
                m._dispatch({})
            self.assertEqual(m._on_fail.get("switch.c2"), attempt + 1)
            self.assertNotIn("switch.c", m._on_fail)
            self.state("switch.c", "off", age=0)
            plant.states = copy.deepcopy(self.states)
            self.now += 1500
            m._dispatch({})
        notes = {
            d["notification_id"]: d["message"]
            for n, d in self.calls
            if n == "persistent_notification/create"
        }
        self.assertEqual(list(notes), ["fbh_valve_c2"])
        self.assertIn(
            "Heizungsaktor Wohnzimmer (switch.c2) schaltet nicht ein",
            notes["fbh_valve_c2"],
        )
        # A valve that stays open after the stop is named, and both are asked again.
        m.request_heat(2, "switch.c", 900, 1)
        m._dispatch({})
        for valve in ("switch.c", "switch.c2"):
            self.state(valve, "on", age=0)
        plant.states = copy.deepcopy(self.states)
        self.now += 700
        m._dispatch({})
        self.calls.clear()
        m.request_heat(2, "switch.c", 0, 0, force_off=True)
        self.assertEqual(self.switched("switch/turn_off"), ["switch.c", "switch.c2"])
        self.state("switch.c", "off", age=0)
        plant.states = copy.deepcopy(self.states)
        self.now += 400
        m._dispatch({})
        self.assertEqual(self.switched("switch/turn_off").count("switch.c2"), 2)
        self.assertIn(
            "(switch.c2) schaltet nicht ab",
            [d["message"] for n, d in self.calls if n.endswith("/create")][-1],
        )

    def test_second_valve_opened_from_outside_is_closed_and_unknown_one_blocks(self):
        self.two_loops()
        self.state("switch.c2", "on", age=0)
        plant = self.start()
        m = plant.components["fbh_manager"]
        self.assertTrue(m.active["2"]["switch.c"]["unmanaged"])
        self.now += 610
        m._dispatch({})
        self.assertEqual(self.switched("switch/turn_off"), ["switch.c", "switch.c2"])
        self.state("switch.c2", "off", age=0)
        plant.states = copy.deepcopy(self.states)
        m._dispatch({})
        self.assertEqual(m.active["2"], {})
        # A valve that does not report may be open: no start, one place kept.
        self.state("switch.c2", "unavailable", age=0)
        plant.states = copy.deepcopy(self.states)
        self.calls.clear()
        self.now += 400
        m.request_heat(2, "switch.c", 900, 5)
        m.request_heat(2, "switch.d", 900, 1)
        m._dispatch({})
        self.assertEqual(self.switched(), ["switch.d"])
        self.assertEqual(m.get_heat_status("switch.c")["state"], "unavailable")

    def test_rooms_with_two_valves_heat_like_the_others(self):
        self.two_loops(limit=3)
        plant = self.start()
        self.run_plant(plant, 7200)

        def count(name, valve):
            return sum(
                1 for n, d in self.calls if n == name and d.get("entity_id") == valve
            )

        self.assertGreaterEqual(count("switch/turn_on", "switch.c"), 1)
        for name in ("switch/turn_on", "switch/turn_off"):
            self.assertEqual(count(name, "switch.c"), count(name, "switch.c2"), name)
        self.assertGreaterEqual(count("switch/turn_on", "switch.d"), 1)
        self.assertIn(plant.report()["room_c"]["decision"], {"heat", "hold", "extend"})

    def test_more_valves_are_checked(self):
        self.cfg["rooms"]["c"]["more_valves"] = ["switch.c2"]
        layout.validate(self.cfg)
        for change, code in (
            (
                ("rooms", "c", "more_valves", ["switch.c2", "switch.c3"]),
                "limit_below_valves",
            ),
            (("circuits", "2", "limit", 1), "limit_below_valves"),
            (("rooms", "c", "more_valves", ["switch.a"]), "duplicate_entity"),
            (("rooms", "c", "more_valves", ["switch.c"]), "duplicate_entity"),
            (("rooms", "c", "more_valves", ["switch.pump"]), "duplicate_entity"),
            (("rooms", "c", "more_valves", ["light.c2"]), "invalid_entity"),
            (("rooms", "c", "more_valves", []), "invalid_profile"),
            (("rooms", "c", "more_valves", "switch.c2"), "invalid_profile"),
        ):
            bad = copy.deepcopy(self.cfg)
            section, key, field, value = change
            bad[section][key][field] = value
            with self.assertRaisesRegex(ValueError, code, msg=change):
                layout.validate(bad)
        # A further valve changes how the room heats: what was learned starts anew.
        plant_module = importlib.import_module(PKG + ".plant")
        root = Path(self.temp.name)
        with_two = plant_module.room_store(root, "c", self.cfg["rooms"]["c"])
        del self.cfg["rooms"]["c"]["more_valves"]
        alone = plant_module.room_store(root, "c", self.cfg["rooms"]["c"])
        self.assertNotEqual(with_two, alone)
        self.assertEqual(
            alone, plant_module.room_store(root, "c", profile()["rooms"]["c"])
        )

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

    def test_missing_sensor_right_after_start_is_no_failure(self):
        # After an HA restart the sensor integration may load after this one.
        self.state("sensor.a", "unavailable")
        plant = self.start()
        room = plant.rooms["a"]
        self.run_plant(plant, 300)
        self.assertEqual(plant.report()["room_a"]["decision"], "starting")
        self.assertIsNone(room._fb)
        self.assertIsNone(room._sensor_bad_since)
        self.assertFalse([d for n, d in self.calls if d.get("entity_id") == "switch.a"])
        # The reading arrives: normal control.
        self.state("sensor.a", "18.5", age=0)
        self.run_plant(plant, 300)
        self.assertIn(plant.report()["room_a"]["decision"], {"heat", "wait", "hold"})
        # Losing it later is a failure at once.
        self.state("sensor.a", "unavailable", age=0)
        self.run_plant(plant, 60)
        self.assertIsNotNone(room._sensor_bad_since)
        # A sensor that never reports is one after the grace time as well.
        self.state("sensor.b", "unavailable")
        late = self.start().rooms["b"]
        self.now += thermostat.START_GRACE + 1
        late._tick({})
        self.assertIsNotNone(late._sensor_bad_since)

    def test_sensor_age_counts_reports_not_only_changes(self):
        plant = self.start(False)
        room = plant.rooms["a"]
        states = copy.deepcopy(self.states)
        reported = datetime.fromtimestamp(self.now - 60, timezone.utc).isoformat()
        states["sensor.a"].update(
            last_updated=datetime.fromtimestamp(
                self.now - 3 * 3600, timezone.utc
            ).isoformat(),
            last_reported=reported,
        )
        plant.update(states)
        room._tick({})
        self.assertAlmostEqual(room._sensor_age, 60, delta=5)

    def test_clock_set_back_keeps_the_learned_model(self):
        model = self.start(False).rooms["a"]._thermal
        model.gain, model.loss, model.tau_index = 0.9, 0.01, 3
        saved = model.snapshot(self.now + 3600)  # saved "in the future"
        fresh = thermostat.ThermalPredictor(20.0, self.now, saved)
        self.assertEqual((fresh.gain, fresh.loss, fresh.tau_index), (0.9, 0.01, 3))
        old = thermostat.ThermalPredictor(20.0, self.now + 9 * DAY, saved)
        self.assertNotEqual(old.gain, 0.9)

    def test_alarm_from_before_a_restart_stays_until_its_cause_is_gone(self):
        def dismissed():
            return {
                d["notification_id"] for n, d in self.calls if n.endswith("/dismiss")
            }

        self.state("sensor.a", "22.5")  # room a needs no heat
        plant = self.start()
        manager = plant.components["fbh_manager"]
        self.run_plant(plant, 3600)
        # Rooms b and c started their valves: those work. Valve a proved nothing.
        self.assertLessEqual({"fbh_valve_b", "fbh_valve_c"}, dismissed())
        self.assertNotIn("fbh_valve_a", dismissed())
        self.now += DAY
        manager._valve_alarms(self.now)
        self.assertIn("fbh_valve_a", dismissed())

        # A pump that is still unreachable keeps its alarm, a reachable one drops it.
        self.cfg["pumps"]["p"] = dict(
            kind="pressure",
            name="Erdgeschoss",
            entity="number.head",
            circuits=["1"],
            mode="select.mode",
            control="sensor.control",
            mode_value="Normal",
            control_value="Konstantdruck",
            delay=180,
        )
        self.state("select.mode", "unavailable")
        self.calls.clear()
        pump = self.start(pump="p").pump
        pump._tick({})
        self.assertEqual(self.calls, [])
        self.state("number.head", "3")
        self.state("select.mode", "Normal")
        self.state("sensor.control", "Konstantdruck")
        pump.host.states = copy.deepcopy(self.states)
        pump._tick({})
        self.assertIn("fbh_pumpe_unreachable", dismissed())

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
