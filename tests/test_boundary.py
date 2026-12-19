"""Exercise dispatch against changing live feedback while the controller worker is busy."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import importlib
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from test_plant import PKG, profile

# Repair issues raised through the issue registry stub: issue_id -> kwargs.
ISSUES = {}


@contextmanager
def adapters():
    def mod(name, **symbols):
        m = types.ModuleType(name)
        m.__dict__.update(symbols)
        return m

    class Temperature:
        VALID_UNITS = {"°C", "°F", "K"}

        @staticmethod
        def convert(value, unit, _to):
            return {"°C": value, "°F": (value - 32) / 1.8, "K": value - 273.15}[unit]

    def create_issue(hass, domain, issue_id, **kwargs):
        ISSUES[issue_id] = kwargs

    modules = {
        k: mod(k)
        for k in (
            "homeassistant",
            "homeassistant.helpers",
            "homeassistant.util",
            "homeassistant.components",
            "homeassistant.components.climate",
        )
    }
    for name, symbols in {
        "const": dict(
            EVENT_HOMEASSISTANT_STOP="stop",
            UnitOfTemperature=types.SimpleNamespace(CELSIUS="°C"),
        ),
        "core": dict(callback=lambda f: f),
        "helpers.dispatcher": dict(async_dispatcher_send=lambda *a: None),
        "helpers.event": dict(
            async_call_later=lambda *a: lambda: None,
            async_track_state_change_event=lambda *a: lambda: None,
            async_track_time_interval=lambda *a: lambda: None,
        ),
        "util.unit_conversion": dict(TemperatureConverter=Temperature),
        "helpers.issue_registry": dict(
            async_create_issue=create_issue,
            async_delete_issue=lambda hass, domain, issue_id: ISSUES.pop(issue_id),
            async_get=lambda hass: types.SimpleNamespace(
                issues={("heizkreispilot", i): v for i, v in ISSUES.items()}
            ),
            IssueSeverity=str,
        ),
        "helpers.entity_registry": dict(
            async_get=lambda hass: types.SimpleNamespace(async_get=lambda e: None)
        ),
        "components.climate.const": dict(DATA_COMPONENT="climate"),
    }.items():
        key = "homeassistant." + name
        modules[key] = mod(key, **symbols)
    modules["homeassistant.helpers"].issue_registry = modules[
        "homeassistant.helpers.issue_registry"
    ]
    modules["homeassistant.helpers"].entity_registry = modules[
        "homeassistant.helpers.entity_registry"
    ]
    with patch.dict(sys.modules, modules):
        yield importlib.import_module(PKG + ".runtime")


class States(dict):
    def async_all(self, domain):
        return [
            types.SimpleNamespace(entity_id=k, **vars(v))
            for k, v in self.items()
            if k.startswith(domain + ".")
        ]


class Bus:
    """One-time listeners like HA: removed before they run, removable only once."""

    def __init__(self):
        self.listeners = []

    def async_listen_once(self, event_type, func):
        self.listeners.append(func)

        def remove():
            if func not in self.listeners:
                raise AssertionError("listener removed twice")
            self.listeners.remove(func)

        return remove

    async def fire(self):
        for func in list(self.listeners):
            self.listeners.remove(func)
            await func(None)


class HABoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        ISSUES.clear()
        module = self.enterContext(adapters())
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=4))
        self.cfg = profile()
        self.calls = []
        self.states = States()
        self.loop = asyncio.get_running_loop()

        async def service(domain, name, data, blocking):
            self.calls.append((domain, name, data))

        self.hass = types.SimpleNamespace(
            loop=self.loop,
            states=self.states,
            config=types.SimpleNamespace(
                path=lambda *x: str(Path(self.temp, *x)),
                time_zone="UTC",
                units=types.SimpleNamespace(temperature_unit="°C"),
            ),
            services=types.SimpleNamespace(async_call=service),
            bus=Bus(),
            data={},
        )
        self.hass.async_add_executor_job = lambda f, *args: self.loop.run_in_executor(
            self.pool, f, *args
        )
        self.tasks = []
        self.entry = types.SimpleNamespace(
            data={"profile": self.cfg},
            options={"active": True},
            entry_id="test",
            async_create_background_task=lambda hass, coro, name: self.tasks.append(
                self.loop.create_task(coro)
            ),
        )
        self.rt = module.Runtime(self.hass, self.entry)
        self.rt.controls = {"a": ("heat", 22), "b": ("heat", 22), "c": ("heat", 22)}
        for r in self.cfg["rooms"].values():
            self.state(r["sensor"], "18", unit="°C")
            self.state(r["valve"], "off")

    def state(self, key, value, unit=None):
        stamp = datetime.now(timezone.utc) - timedelta(minutes=30)
        self.states[key] = types.SimpleNamespace(
            state=value,
            last_changed=stamp,
            last_updated=stamp,
            attributes={"unit_of_measurement": unit},
        )

    async def test_home_fixed_away_and_tracker_loss(self):
        manager = self.rt.comfort
        rule = {
            "name": "Office",
            "target": "climate.trv",
            "home": 21,
            "away": 18,
            "people": ["person.a", "person.b"],
            "delay": 2,
        }
        self.state("climate.trv", "heat")
        self.states["climate.trv"].attributes.update(
            temperature=20, target_temp_step=0.5
        )
        self.state("person.a", "home")
        self.rt.active = False
        self.assertEqual((await manager.apply("r", rule))["phase"], "home")
        self.assertEqual(self.calls, [])
        self.rt.active = True
        await manager.apply("r", rule)
        await manager.apply("r", rule)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][2]["temperature"], 21)
        self.state("person.a", "not_home")
        self.assertEqual((await manager.apply("r", rule))["phase"], "unknown")
        self.state("person.b", "work")
        left = self.states["person.b"].last_changed = datetime.now(timezone.utc)
        # Not lowered yet: while waiting the room follows its plan for being home.
        report = await manager.apply("r", {**rule, "home": 21.5})
        self.assertEqual((report["phase"], report["target_celsius"]), ("waiting", 21.5))
        self.assertEqual(self.calls[-1][2]["temperature"], 21.5)
        self.assertEqual(manager.since["r"], left.timestamp())
        # A reload does not start the delay again: HA knows since when they are away.
        manager.rules = {"r": rule}
        reloaded = type(manager)(self.rt)
        reloaded.native_target("r", rule)
        self.assertEqual(reloaded.since["r"], left.timestamp())
        # Neither does a restart, after which HA no longer knows it.
        await manager.save()
        restarted = type(manager)(self.rt)
        restarted.rules = manager.rules
        await restarted.load()
        self.states["person.b"].last_changed += timedelta(minutes=1)
        self.assertEqual(restarted.native_target("r", rule)[0], "waiting")
        self.assertEqual(restarted.since["r"], left.timestamp())
        # A tracker without a state neither lowers nor restarts the delay.
        self.state("person.a", "unavailable")
        self.assertEqual((await manager.apply("r", rule))["phase"], "unknown")
        self.state("person.a", "not_home")
        self.assertEqual(manager.since["r"], left.timestamp())
        manager.since["r"] -= 121
        self.assertEqual((await manager.apply("r", rule))["phase"], "away")
        self.assertEqual(self.calls[-1][2]["temperature"], 18)
        calls = len(self.calls)
        self.state("climate.trv", "off")
        self.assertEqual(
            (await manager.apply("r", {**rule, "people": []}))["output"], "paused"
        )
        self.assertEqual(len(self.calls), calls)
        self.assertNotIn("r", manager.since)

    async def test_thermostat_that_drops_the_setpoint_is_reported(self):
        manager = self.rt.comfort
        clock = self.enterContext(
            patch(type(manager).__module__ + ".time.monotonic", return_value=1000)
        )
        rule = {"name": "Fitness", "target": "climate.trv", "home": 17}
        manager.rules = {"r": rule}
        self.thermostat(temperature=13, target_temp_step=0.5)
        trv = self.states["climate.trv"].attributes
        await manager.evaluate()
        self.assertEqual(len(self.calls), 1)
        # Accepted, then back to 13 again and again.
        for _ in range(3):
            self.assertNotIn("setpoint_rejected_r", ISSUES)
            trv["temperature"] = 17
            await manager.evaluate()
            trv["temperature"] = 13
            clock.return_value += 130
            await manager.evaluate()
        self.assertEqual(len(self.calls), 4)
        issue = ISSUES["setpoint_rejected_r"]
        self.assertEqual(issue["translation_key"], "setpoint_rejected")
        self.assertEqual(
            issue["translation_placeholders"],
            {"name": "Fitness", "thermostat": "climate.trv"},
        )
        # It leaves once the setpoint has held for a quarter of an hour.
        trv["temperature"] = 17
        clock.return_value += 600
        await manager.evaluate()
        self.assertIn("setpoint_rejected_r", ISSUES)
        clock.return_value += 400
        await manager.evaluate()
        self.assertNotIn("setpoint_rejected_r", ISSUES)
        self.assertEqual(len(self.calls), 4)

    async def test_existing_schedule_or_boost_keeps_ownership(self):
        manager = self.rt.comfort
        self.state("climate.old", "heat")
        self.states["climate.old"].attributes.update(temperature=26)
        rule = {"target": "climate.old", "reference": "climate.old", "home": 22}
        result = await manager.apply("r", rule)
        self.assertEqual(result["target_celsius"], 26)
        self.assertEqual(self.calls, [])
        self.state("climate.new", "heat")
        self.states["climate.new"].attributes.update(temperature=22)
        await manager.apply("r", {**rule, "target": "climate.new"})
        self.assertEqual(
            self.calls[-1][2], {"entity_id": "climate.new", "temperature": 26}
        )
        self.state("climate.old", "unavailable")
        result = await manager.apply("r", {**rule, "target": "climate.new"})
        self.assertEqual(result["phase"], "source_paused")
        self.assertEqual(len(self.calls), 1)

    async def test_room_priority_and_boost_expiry(self):
        manager = self.rt.comfort
        rule = {
            "target": "climate.trv",
            "home": 22.5,
            "away": 22,
            "delay": 0,
            "home_signal": "input_boolean.home",
            "guest": "input_boolean.guest",
            "device": "input_boolean.cinema",
            "device_temp": 25.5,
            "device_start": "20:00",
            "device_end": "22:00",
            "manual": "input_boolean.hand",
            "manual_value": "input_number.hand",
            "boost": "switch.fan",
            "boost_temp": 26,
            "boost_minutes": 30,
            "windows": ["binary_sensor.window"],
            "window_temp": 12,
            "window_minutes": 0,
            "schedule": "schedule.room",
            "scheduled": 23,
        }
        manager.rules = {"room": rule}
        self.state("input_boolean.home", "off")
        self.state("input_boolean.guest", "off")
        self.assertEqual(manager.native_target("room", rule)[:2], ("away", 22))
        self.state("input_boolean.guest", "on")
        self.state("schedule.room", "on")
        self.state("input_boolean.cinema", "on")
        clock = datetime(2026, 12, 6, 21, tzinfo=timezone.utc)
        path = manager.__class__.__module__
        with patch(path + ".datetime") as dt:
            dt.now.return_value = clock
            self.assertEqual(manager.native_target("room", rule)[:2], ("device", 25.5))
            dt.now.return_value = clock + timedelta(hours=1)
            self.assertEqual(manager.native_target("room", rule)[:2], ("schedule", 23))
        self.state("input_boolean.hand", "on")
        self.state("input_number.hand", "24")
        self.assertEqual(manager.native_target("room", rule)[:2], ("manual", 24))
        old = types.SimpleNamespace(state="off")
        new = types.SimpleNamespace(state="on", entity_id="switch.fan", attributes={})
        with patch(path + ".time.time", return_value=1000):
            manager.on_boost(
                types.SimpleNamespace(data={"old_state": old, "new_state": new})
            )
            phase, value, details = manager.native_target("room", rule)
            self.assertEqual(
                (phase, value, details["boost_remaining_minutes"]), ("boost", 26, 30)
            )
            self.state("binary_sensor.window", "on")
            self.assertEqual(manager.native_target("room", rule)[:2], ("window", 12))
            self.state("binary_sensor.window", "off")
            self.assertEqual(manager.native_target("room", rule)[:2], ("boost", 26))
        with patch(path + ".time.time", return_value=2800):
            self.assertEqual(manager.native_target("room", rule)[:2], ("manual", 24))

    async def test_boost_by_hand_and_back_to_plan(self):
        manager = self.rt.comfort
        rule = {"name": "Bath", "target": "climate.trv", "home": 21}
        manager.rules = {"r": rule}
        path = manager.__class__.__module__
        with patch(path + ".time.time", return_value=1000):
            # No values of its own: an hour, two degrees above home.
            manager.boost("r")
            phase, value, details = manager.native_target("r", rule)
            self.assertEqual(
                (phase, value, details["boost_remaining_minutes"]), ("boost", 23, 60)
            )
            manager.boost("r", 9999)  # never longer than four hours
            self.assertEqual(manager.boost_end["r"], 1000 + 240 * 60)
            rule.update(boost_temp=26, boost_minutes=20)
            manager.boost("r")
            self.assertEqual(manager.native_target("r", rule)[:2], ("boost", 26))
            self.assertEqual(manager.boost_end["r"], 1000 + 20 * 60)
            # A reload in between does not end it.
            await manager.save()
            restarted = manager.__class__(self.rt)
            restarted.rules = manager.rules
            await restarted.load()
            self.assertEqual(restarted.boost_end, {"r": 2200})
            # Back to the plan ends the boost and a change made by hand.
            manager.override["r"] = (25, 5000)
            manager.resume("r")
            self.assertEqual(manager.native_target("r", rule)[:2], ("fixed", 21))
            self.assertEqual((manager.boost_end, manager.override), ({}, {}))
        with patch(path + ".time.time", return_value=3000):
            # An ended boost is not restored.
            await restarted.save()
            late = manager.__class__(self.rt)
            late.rules = manager.rules
            await late.load()
            self.assertEqual(late.boost_end, {})

    async def test_setpoint_chosen_in_the_card_is_held_then_the_plan_returns(self):
        manager = self.rt.comfort
        rule = {"name": "Bath", "target": "climate.trv", "home": 21}
        manager.rules = {"r": rule}
        path = manager.__class__.__module__
        with patch(path + ".time.time", return_value=1000):
            # Held although the room names no hold time: two hours.
            manager.hold("r", 23.5)
            phase, value, details = manager.native_target("r", rule)
            self.assertEqual((phase, value), ("override", 23.5))
            self.assertEqual(details["override_remaining_minutes"], 120)
            await manager.save()
            restarted = manager.__class__(self.rt)
            restarted.rules = manager.rules
            await restarted.load()
            self.assertEqual(restarted.override, {"r": (23.5, 8200)})
            self.assertEqual(restarted.native_target("r", rule)[0], "override")
            # The room's own time counts when it has one.
            rule["override_minutes"] = 30
            manager.hold("r", 22)
            self.assertEqual(manager.override["r"], (22, 2800))
            del rule["override_minutes"]
            # A change at the thermostat itself is not held without that time.
            manager.chosen.clear()
            self.assertEqual(manager.native_target("r", rule)[:2], ("fixed", 21))
            self.assertEqual(manager.override, {})
            manager.hold("r", 23.5)
        with patch(path + ".time.time", return_value=1000 + 121 * 60):
            self.assertEqual(manager.native_target("r", rule)[:2], ("fixed", 21))
            self.assertEqual((manager.override, manager.chosen), ({}, set()))

    async def test_device_comfort_follows_the_device_and_its_time_window(self):
        manager = self.rt.comfort
        # A profile as it was stored before the card could edit it.
        rule = {
            "name": "Wohnzimmer",
            "target": "climate.trv",
            "home": 22,
            "device": "input_boolean.szenebeamer",
            "device_temp": 24,
            "device_start": "20:00",
            "device_end": "22:00",
        }
        manager.rules = {"room": rule}
        path = manager.__class__.__module__
        evening = datetime(2026, 12, 6, 21, tzinfo=timezone.utc)

        def target(at, **fields):
            with patch(path + ".datetime") as dt:
                dt.now.return_value = at
                return manager.native_target("room", {**rule, **fields})[:2]

        self.state("input_boolean.szenebeamer", "on")
        self.assertEqual(target(evening), ("device", 24))
        self.assertEqual(target(evening + timedelta(hours=1)), ("fixed", 22))
        self.state("input_boolean.szenebeamer", "off")
        self.assertEqual(target(evening), ("fixed", 22))
        # A window past midnight, and none at all.
        self.state("input_boolean.szenebeamer", "on")
        late = {"device_start": "23:00", "device_end": "02:00"}
        self.assertEqual(target(evening, **late), ("fixed", 22))
        self.assertEqual(target(evening + timedelta(hours=4), **late), ("device", 24))
        always = {"device_start": None, "device_end": None}
        self.assertEqual(target(evening + timedelta(hours=9), **always), ("device", 24))
        # A player is on unless it is off; a switch has to be on.
        player = {"device": "media_player.tv", **always}
        for state, phase in (
            ("playing", "device"),
            ("idle", "device"),
            ("paused", "device"),
            ("off", "fixed"),
            ("standby", "fixed"),
            ("unavailable", "fixed"),
        ):
            self.state("media_player.tv", state)
            self.assertEqual(target(evening, **player)[0], phase, state)
        self.state("input_boolean.szenebeamer", "unavailable")
        self.assertEqual(target(evening), ("fixed", 22))
        # Nobody home: the device changes nothing.
        self.state("input_boolean.szenebeamer", "on")
        self.state("person.a", "not_home")
        away = {"people": ["person.a"], "away": 18, "delay": 0}
        self.assertEqual(target(evening, **away), ("away", 18))

    async def test_changed_rule_values_need_no_new_start(self):
        rt = self.rt
        rule = {"name": "Bath", "target": "climate.trv", "home": 21}
        rt.profile = {**self.cfg, "comfort": {"r": rule}}
        rt.comfort.rules = rt.profile["comfort"]
        rt.running = True
        rt.comfort.boost_end["r"] = 10**10
        rt.comfort.since["r"] = 5

        def changed(**fields):
            return {**rt.profile, "comfort": {"r": {**rule, **fields}}}

        # Temperatures, times and contacts are taken over while all keeps running.
        slots = [{"days": ["mon"], "start": "06:00", "end": "08:00", "temperature": 23}]
        new = changed(home=22, slots=slots, windows=["binary_sensor.w"], window_temp=15)
        self.assertTrue(rt.adopt(new, True))
        self.assertIs(rt.profile, new)
        self.assertIs(rt.comfort.rules, new["comfort"])
        self.assertEqual(
            (rt.comfort.boost_end["r"], rt.comfort.since["r"]), (10**10, 5)
        )
        with_device = changed(device="media_player.tv", device_temp=24)
        self.assertTrue(rt.adopt(with_device, True))
        self.assertTrue(rt.adopt(new, True))
        # Whatever adds, removes or renames an entity, or changes what is
        # switched, starts anew.
        for other in (
            changed(name="Bathroom"),
            changed(target="climate.other"),
            changed(override_minutes=30),
            changed(boost="switch.fan", boost_temp=25, boost_minutes=30),
            changed(radiator={"sensor": "sensor.x"}),
            {**rt.profile, "comfort": {}},
            {**rt.profile, "setback": {"start": "22:00", "end": "06:00", "delta": 1}},
        ):
            self.assertFalse(rt.adopt(other, True))
        self.assertFalse(rt.adopt(new, False))  # the operating mode
        self.assertIs(rt.profile, new)
        rt.running = False
        self.assertFalse(rt.adopt(changed(home=23), True))

    async def test_radiator_feedback_and_stale_sensor_fallback(self):
        manager = self.rt.comfort
        self.state("sensor.room", "23.5", unit="°C")
        self.state("climate.trv", "heat")
        self.states["climate.trv"].attributes.update(
            current_temperature=23.5,
            temperature=23,
            min_temp=5,
            max_temp=30,
            target_temp_step=0.5,
        )
        rule = {
            "target": "climate.trv",
            "home": 23,
            "radiator": {"sensor": "sensor.room"},
        }
        self.rt.active = False
        report = await manager.apply("r", rule)
        self.assertLess(report["radiator_command_celsius"], 23)
        self.assertEqual(self.calls, [])
        self.rt.active = True
        report = await manager.apply("r", rule)
        self.assertEqual(report["target_celsius"], 23)
        self.assertEqual(
            self.calls[-1][2], {"entity_id": "climate.trv", "temperature": 22.5}
        )
        self.states["climate.trv"].attributes["temperature"] = 22.5
        # Sensors that report on change only stay quiet for more than an hour.
        self.states["sensor.room"].last_updated -= timedelta(hours=2)
        report = await manager.apply("r", rule)
        self.assertEqual(report["radiator_control"], "correction")
        self.states["sensor.room"].last_updated -= timedelta(hours=2)
        report = await manager.apply("r", rule)
        self.assertEqual(report["radiator_control"], "fallback")
        self.assertEqual(self.calls[-1][2]["temperature"], 23)
        self.states["climate.trv"].state = "auto"
        await manager.apply("r", rule)
        self.assertEqual(len(self.calls), 2)

    async def test_radiator_offset_is_learned_near_the_setpoint_only(self):
        radiator = self.rt.comfort.radiator
        clock = self.enterContext(
            patch(radiator.__class__.__module__ + ".time.monotonic")
        )

        def learn(room, head, minutes=1, limit=3):
            for _ in range(minutes):
                clock.return_value += 60
                value = radiator.learn("r", 23, room, head, limit)
            return value

        clock.return_value = 0
        self.assertEqual(learn(22.8, 22.8), 0)  # first reading only starts the clock
        # 0.2 K too cold for an hour raises the command by 0.2 K.
        self.assertAlmostEqual(learn(22.8, 22.8, 60), 0.2, places=2)
        held = radiator.offset["r"]
        # A transition, a reading on the setpoint and a long gap teach nothing.
        self.assertEqual(learn(21.0, 21.0, 30), held)
        self.assertEqual(learn(23.0, 23.0, 30), held)
        clock.return_value += 86400
        self.assertAlmostEqual(learn(22.8, 22.8), held + 0.2 * 120 / 3600, places=4)
        # At the correction limit and with a closed valve the offset stands still.
        held = radiator.offset["r"]
        self.assertEqual(learn(22.8, 25.8, 30), held)
        radiator.offset["r"] = -0.9
        self.assertEqual(learn(23.2, 23.2, 30), -0.9)
        # Too warm with a valve that still regulates lowers it again.
        radiator.offset["r"] = 0.5
        self.assertLess(learn(23.2, 23.2, 30), 0.5)
        self.assertEqual(radiator.__class__.__module__.rsplit(".", 1)[1], "radiator")

    async def test_radiator_command_is_steady_and_offset_survives_restart(self):
        manager = self.rt.comfort
        clock = self.enterContext(
            patch(manager.__class__.__module__ + ".time.monotonic", return_value=1000)
        )
        self.state("sensor.room", "22.9", unit="°C")
        self.state("climate.trv", "heat")
        self.states["sensor.room"].last_updated = datetime.now(timezone.utc)
        trv = self.states["climate.trv"].attributes
        trv.update(
            current_temperature=23.2,
            temperature=23,
            min_temp=5,
            max_temp=30,
            target_temp_step=0.5,
        )
        rule = {
            "target": "climate.trv",
            "home": 23,
            "radiator": {"sensor": "sensor.room"},
        }
        manager.rules = {"r": rule}
        await manager.apply("r", rule)
        self.assertEqual(self.calls[-1][2]["temperature"], 23.5)
        trv["temperature"] = 23.5
        # The wanted value hovers between two steps: the command stays.
        trv["current_temperature"] = 23.1
        report = await manager.apply("r", rule)
        self.assertEqual((report["output"], len(self.calls)), ("confirmed", 1))
        # A clear change follows after the pause between two corrections.
        trv["current_temperature"] = 22.9
        report = await manager.apply("r", rule)
        self.assertEqual((report["output"], len(self.calls)), ("rate_limited", 1))
        clock.return_value += 200
        await manager.apply("r", rule)
        self.assertEqual(self.calls[-1][2]["temperature"], 23.0)
        # A new setpoint is sent at once.
        trv["temperature"] = 23.0
        rule["home"] = 21
        await manager.apply("r", rule)
        self.assertEqual(len(self.calls), 3)
        self.assertLess(self.calls[-1][2]["temperature"], 22)
        manager.radiator.offset["r"] = 0.6
        await manager.save()
        fresh = manager.__class__(self.rt)
        fresh.rules = {"r": rule}
        await fresh.load()
        self.assertEqual(fresh.radiator.offset, {"r": 0.6})

    async def test_radiator_correction_that_moves_no_valve_is_not_sent(self):
        manager = self.rt.comfort
        clock = self.enterContext(
            patch(manager.__class__.__module__ + ".time.monotonic", return_value=1000)
        )
        self.state("sensor.room", "22.9", unit="°C")
        self.state("climate.trv", "heat")
        self.states["sensor.room"].last_updated = datetime.now(timezone.utc)
        trv = self.states["climate.trv"].attributes
        trv.update(
            current_temperature=24.5,
            temperature=24,
            min_temp=5,
            max_temp=30,
            target_temp_step=0.5,
        )
        rule = {
            "target": "climate.trv",
            "home": 22,
            "radiator": {"sensor": "sensor.room"},
        }
        manager.rules = {"r": rule}

        async def step(head, seconds=200):
            clock.return_value += seconds
            trv["current_temperature"] = head
            report = await manager.apply("r", rule)
            return report["output"], report["radiator_command_celsius"]

        # The first command of a setpoint is always sent.
        await manager.apply("r", rule)
        self.assertEqual(self.calls[-1][2]["temperature"], 22.5)
        trv["temperature"] = 22.5
        # Warmer head, higher command, still far below it: the valve is closed
        # either way and the thermostat is left alone.
        self.assertEqual(await step(25.5), ("held", 23.5))
        self.assertEqual(await step(26.0), ("held", 24.0))
        self.assertEqual(len(self.calls), 1)
        # Near the head temperature a correction counts again.
        self.assertEqual((await step(23.0))[0], "awaiting_feedback")
        self.assertEqual(self.calls[-1][2]["temperature"], 21.0)
        trv["temperature"] = 21.0
        # A new setpoint is sent at once, also with a closed valve.
        self.assertEqual((await step(25.5))[0], "held")
        rule["home"] = 20
        await step(25.5, seconds=1)
        self.assertEqual(self.calls[-1][2]["temperature"], 19.5)
        self.assertEqual(len(self.calls), 3)
        # A cold room: far above the head the valve is fully open either way.
        trv["temperature"] = 19.5
        rule["home"] = 22
        self.state("sensor.room", "20.0", unit="°C")
        self.states["sensor.room"].last_updated = datetime.now(timezone.utc)
        await step(20.5)
        self.assertEqual(self.calls[-1][2]["temperature"], 24.5)
        trv["temperature"] = 24.5
        self.assertEqual(await step(20.0), ("held", 24.0))
        self.assertEqual(len(self.calls), 4)
        self.assertFalse(ISSUES.get("setpoint_rejected_r"))
        # An open window sends its own setpoint, however warm the head is.
        rule.update(windows=["binary_sensor.w"], window_temp=12, window_minutes=0)
        self.state("binary_sensor.w", "on")
        trv["temperature"] = 12.5
        self.assertEqual((await step(26.0))[0], "awaiting_feedback")
        self.assertEqual(self.calls[-1][2]["temperature"], 12)
        sent = len(self.calls)
        self.assertEqual((await step(26.0))[0], "awaiting_feedback")
        self.assertEqual(len(self.calls), sent + 1)

    async def test_alarms_are_repair_issues_that_leave_with_their_cause(self):
        note = "persistent_notification/"
        before = len(self.calls)
        text = "Bad: Raumsensor sensor.a ohne Wert."
        alarm = {"notification_id": "fbh_a_sensor", "title": "x", "message": text}
        await self.rt.async_service(None, note + "create", alarm)
        self.assertEqual(len(self.calls), before)  # no notification beside it
        issue = ISSUES["alarm_heating_fbh_a_sensor"]
        self.assertEqual(
            (issue["translation_key"], issue["severity"]), ("alarm_sensor", "error")
        )
        self.assertEqual(issue["translation_placeholders"], {"message": text})
        self.assertTrue(issue["is_persistent"])  # an HA restart repairs nothing
        kinds = {
            (None, "fbh_a_cold"): ("alarm_cold", "warning"),
            (None, "fbh_valve_a"): ("alarm_valve", "error"),
            ("p", "fbh_pumpe_write"): ("alarm_pump_write", "error"),
        }
        for (pump, name), expected in kinds.items():
            await self.rt.async_service(
                pump, note + "create", {"notification_id": name, "message": "m"}
            )
            issue = ISSUES[f"alarm_{pump or 'heating'}_{name}"]
            self.assertEqual((issue["translation_key"], issue["severity"]), expected)
        # A reload keeps what the installation can still raise.
        self.rt.prune_issues()
        self.assertIn("alarm_heating_fbh_a_sensor", ISSUES)
        self.assertNotIn("alarm_p_fbh_pumpe_write", ISSUES)  # no such pump
        await self.rt.async_service(
            None, note + "dismiss", {"notification_id": "fbh_a_sensor"}
        )
        self.assertNotIn("alarm_heating_fbh_a_sensor", ISSUES)
        # Observation raises no alarm and keeps none.
        self.rt.active = False
        self.rt.prune_issues()
        self.assertEqual([i for i in ISSUES if i.startswith("alarm_")], [])

    async def test_valve_may_start_ahead_of_an_expected_rise(self):
        self.state("sensor.a", "22.4", unit="°C")
        for lane in self.rt.lanes:
            await lane.run(initial=True)
        start = ("switch/turn_on", {"entity_id": "switch.a"})
        with self.assertRaises(ValueError):
            await self.rt.async_service(None, *start)
        self.rt.lanes[0].plant.rooms["a"].ceiling = 23.0
        self.assertTrue(await self.rt.async_service(None, *start))

    async def test_aqara_refresh_and_selector_fallback(self):
        manager = self.rt.comfort.radiator
        settings = {"input": "number.external", "selector": "select.sensor"}
        self.state("number.external", "unknown", unit="°C")
        self.state("select.sensor", "internal")
        self.assertEqual(await manager.sync(settings, 23), "awaiting_external")
        self.assertEqual([x[:2] for x in self.calls], [("number", "set_value")])
        self.states["number.external"].state = "23.0"
        await manager.sync(settings, 23)
        self.assertEqual(
            self.calls[-1],
            (
                "select",
                "select_option",
                {"option": "external", "entity_id": "select.sensor"},
            ),
        )
        self.states["select.sensor"].state = "external"
        manager.last_sync["number.external"] = (23, float("-inf"))
        manager.last_attempt.pop("number.external")
        await manager.sync(settings, 23)
        self.assertEqual(self.calls[-1][:2], ("number", "set_value"))
        await manager.sync(settings, None)
        self.assertEqual(self.calls[-1][2]["option"], "internal")

    async def test_stale_pending_plan_cannot_start_after_off(self):
        self.rt.controls["a"] = ("off", 22)
        with self.assertRaises(ValueError):
            await self.rt.async_service(
                None, "switch/turn_on", {"entity_id": "switch.a"}
            )
        self.assertEqual(self.calls, [])

    async def test_fahrenheit_and_missing_unit(self):
        self.state("sensor.a", "68", "°F")
        self.state("sensor.b", "21", None)
        snap = self.rt.snapshot()
        self.assertAlmostEqual(float(snap["sensor.a"]["state"]), 20)
        self.assertEqual(snap["sensor.b"]["state"], "unavailable")

    async def test_interlock_rechecks_live_capacity(self):
        self.state("switch.b", "unavailable")
        with self.assertRaisesRegex(ValueError, "capacity"):
            await self.rt.async_service(
                None, "switch/turn_on", {"entity_id": "switch.a"}
            )
        self.state("switch.b", "off")
        await self.rt.async_service(None, "switch/turn_on", {"entity_id": "switch.a"})
        self.assertEqual(self.calls[-1][:2], ("switch", "turn_on"))

    async def test_preview_blocks_both_pump_and_valve(self):
        self.rt.active = False
        for pump, entity in ((None, "switch.a"), ("p", "switch.pump")):
            with self.assertRaises(RuntimeError):
                await self.rt.async_service(
                    pump, "switch/turn_on", {"entity_id": entity}
                )
        self.assertFalse(self.calls)

    async def test_no_pump_start_after_last_open_valve_closed(self):
        with self.assertRaisesRegex(ValueError, "No open valve"):
            await self.rt.async_service(
                "p", "switch/turn_on", {"entity_id": "switch.pump"}
            )

    async def test_worker_starts_observes_and_releases_software_outputs(self):
        for lane in self.rt.lanes:
            await lane.run(initial=True)
        self.assertEqual(set(self.rt.reports), {"room_a", "room_b", "room_c", "pump_p"})
        await self.rt.stop()
        off = {
            d["entity_id"]
            for domain, name, d in self.calls
            if (domain, name) == ("switch", "turn_off")
        }
        self.assertEqual(off, {"switch.b", "switch.c", "switch.pump"})

    async def test_stop_event_and_unload_release_outputs_once(self):
        await self.rt.start()
        await asyncio.gather(*self.tasks)
        await self.hass.bus.fire()
        self.assertTrue(self.rt.stopping)
        self.assertIsNone(self.rt.stop_listener)
        await self.rt.stop()  # the entry unload after an HA stop is a no-op
        off = [
            d["entity_id"]
            for domain, name, d in self.calls
            if (domain, name) == ("switch", "turn_off")
        ]
        self.assertEqual(sorted(off), ["switch.b", "switch.c", "switch.pump"])

    async def test_reload_removes_stop_listener(self):
        await self.rt.start()
        await asyncio.gather(*self.tasks)
        await self.rt.stop()
        self.assertEqual(self.hass.bus.listeners, [])

    async def test_input_changes_are_coalesced(self):
        manager = self.rt.comfort
        comfort = sys.modules[type(manager).__module__]
        manager.rules = {
            "office": {
                "name": "Office",
                "target": "climate.trv",
                "home": 21,
                "away": 18,
                "people": ["person.a"],
                "windows": ["binary_sensor.window"],
                "window_temp": 12,
                "window_minutes": 0,
                "schedule": "schedule.office",
                "scheduled": 22,
            }
        }
        watched, scheduled = [], []

        def track(hass, ids, func):
            watched.extend(ids)
            return lambda: None

        def later(hass, delay, action):
            scheduled.append(action)
            return lambda: scheduled.remove(action)

        self.state("climate.trv", "heat")
        self.states["climate.trv"].attributes.update(temperature=21)
        self.state("person.a", "home")
        self.state("binary_sensor.window", "on")
        with (
            patch.object(comfort, "async_track_state_change_event", track),
            patch.object(comfort, "async_call_later", later),
        ):
            manager.start()
            manager.request_update()
            self.assertEqual(
                set(watched),
                {"person.a", "binary_sensor.window", "schedule.office"},
            )
            self.assertEqual(len(scheduled), 1)
            await scheduled.pop()(None)
        self.assertIsNone(manager.pending)
        self.assertEqual(self.rt.reports["comfort_office"]["phase"], "window")
        self.assertEqual(self.calls[-1][2]["temperature"], 12)

    def thermostat(self, mode="heat", **attrs):
        self.state("climate.trv", mode)
        self.states["climate.trv"].attributes.update(attrs)

    async def test_change_at_thermostat_is_held_then_released(self):
        manager = self.rt.comfort
        path = type(manager).__module__
        rule = {
            "name": "Bad",
            "target": "climate.trv",
            "home": 21,
            "override_minutes": 60,
            "windows": ["binary_sensor.window"],
            "window_temp": 12,
            "window_minutes": 0,
        }
        manager.rules = {"r": rule}
        self.thermostat(temperature=20, target_temp_step=0.5)
        await manager.apply("r", rule)
        self.assertEqual(self.calls[-1][2]["temperature"], 21)
        # A window sends 12 before the thermostat reported 21; the late 21 is ours.
        self.state("binary_sensor.window", "on")
        await manager.apply("r", rule)
        self.assertEqual(self.calls[-1][2]["temperature"], 12)
        self.state("binary_sensor.window", "off")
        self.states["climate.trv"].attributes["temperature"] = 21
        self.assertEqual((await manager.apply("r", rule))["phase"], "fixed")
        self.states["climate.trv"].attributes["temperature"] = 23.5  # by hand
        report = await manager.apply("r", rule)
        self.assertEqual(
            (report["phase"], report["target_celsius"], report["output"]),
            ("override", 23.5, "confirmed"),
        )
        self.assertEqual(report["override_remaining_minutes"], 60)
        self.assertEqual(len(self.calls), 2)
        # An open window still wins; the override resumes afterwards.
        self.state("binary_sensor.window", "on")
        self.assertEqual((await manager.apply("r", rule))["phase"], "window")
        self.state("binary_sensor.window", "off")
        self.assertEqual((await manager.apply("r", rule))["phase"], "override")
        # A restart keeps the override.
        await manager.save()
        fresh = type(manager)(self.rt)
        fresh.rules = manager.rules
        await fresh.load()
        self.assertEqual(fresh.override["r"], manager.override["r"])
        # It ends after override_minutes.
        with patch(path + ".time.time", return_value=manager.override["r"][1] + 1):
            report = await manager.apply("r", rule)
        self.assertEqual(report["phase"], "fixed")
        self.assertEqual(self.calls[-1][2]["temperature"], 21)
        self.states["climate.trv"].attributes["temperature"] = 21
        await manager.apply("r", rule)
        # Turning it back to the profile value ends a new override at once.
        self.states["climate.trv"].attributes["temperature"] = 22
        self.assertEqual((await manager.apply("r", rule))["phase"], "override")
        self.states["climate.trv"].attributes["temperature"] = 21
        self.assertEqual((await manager.apply("r", rule))["phase"], "fixed")
        self.assertEqual(manager.override, {})
        # Without override_minutes the profile value is restored as before.
        self.states["climate.trv"].attributes["temperature"] = 24
        rule["override_minutes"] = 0
        report = await manager.apply("r", rule)
        self.assertEqual(
            (report["phase"], report["output"]), ("fixed", "awaiting_feedback")
        )
        self.assertEqual(self.calls[-1][2]["temperature"], 21)

    async def test_time_windows(self):
        manager = self.rt.comfort
        module = sys.modules[type(manager).__module__]
        slots = [
            {
                "days": ["mon", "tue", "wed", "thu", "fri"],
                "start": "06:00",
                "end": "08:00",
                "temperature": 22,
            },
            {"days": ["sun"], "start": "22:00", "end": "06:00", "temperature": 19},
        ]
        monday = datetime(2026, 12, 7, 7, tzinfo=timezone.utc)
        self.assertEqual(module.active_slot(slots, monday)["temperature"], 22)
        self.assertIsNone(module.active_slot(slots, monday.replace(hour=8)))
        # The Sunday window runs past midnight into Monday.
        self.assertEqual(
            module.active_slot(slots, monday.replace(hour=5))["temperature"], 19
        )
        sunday = monday - timedelta(days=1)
        self.assertEqual(
            module.active_slot(slots, sunday.replace(hour=23))["temperature"], 19
        )
        self.assertIsNone(module.active_slot(slots, sunday.replace(hour=5)))
        rule = {"target": "climate.trv", "home": 20, "slots": slots}
        with patch(type(manager).__module__ + ".datetime") as dt:
            dt.now.return_value = monday
            self.assertEqual(manager.native_target("r", rule)[:2], ("schedule", 22))
            dt.now.return_value = monday.replace(hour=9)
            self.assertEqual(manager.native_target("r", rule)[:2], ("fixed", 20))

    async def test_device_program_warns_or_is_left(self):
        manager = self.rt.comfort
        rule = {"name": "Bad", "target": "climate.trv", "home": 21}
        self.thermostat(
            "auto",
            temperature=21,
            hvac_modes=["off", "heat", "auto"],
            preset_mode="week_program_1",
        )
        report = await manager.apply("r", rule)
        self.assertTrue(report["device_program"])
        self.assertEqual(
            ISSUES["device_program_r"]["translation_key"], "device_program"
        )
        self.assertEqual(self.calls, [])
        rule["device_program"] = "force_manual"
        await manager.apply("r", rule)
        self.assertEqual(
            self.calls,
            [
                (
                    "climate",
                    "set_hvac_mode",
                    {"entity_id": "climate.trv", "hvac_mode": "heat"},
                )
            ],
        )
        await manager.apply("r", rule)
        self.assertEqual(len(self.calls), 1)  # retried after two minutes at most
        self.thermostat("heat", temperature=21, preset_mode="none")
        await manager.apply("r", rule)
        self.assertNotIn("device_program_r", ISSUES)
        # Observation mode only warns.
        self.rt.active = False
        self.thermostat("auto", temperature=21, hvac_modes=["off", "heat", "auto"])
        await manager.apply("r", rule)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("device_program_r", ISSUES)
        rule["device_program"] = "ignore"
        await manager.apply("r", rule)
        self.assertNotIn("device_program_r", ISSUES)

    async def test_old_thermostat_still_switching_a_valve(self):
        self.cfg["rooms"]["a"]["valve"] = "switch.heizungsaktor_bad"
        self.state("climate.thermostat_ki_bad", "heat")
        self.state("climate.other", "heat")
        self.states["climate.other"].attributes["heater"] = "switch.b"
        self.state("climate.idle", "off")
        self.states["climate.idle"].attributes["heater"] = "switch.c"
        self.rt.check_conflicts()
        self.assertEqual(
            set(ISSUES), {"actuator_conflict_heizungsaktor_bad", "actuator_conflict_b"}
        )
        issue = ISSUES["actuator_conflict_heizungsaktor_bad"]
        self.assertEqual(issue["severity"], "error")
        self.assertEqual(
            issue["translation_placeholders"]["thermostats"],
            "climate.thermostat_ki_bad",
        )
        self.states["climate.thermostat_ki_bad"].state = "off"
        self.states["climate.other"].state = "off"
        self.rt.check_conflicts()
        self.assertEqual(ISSUES, {})
