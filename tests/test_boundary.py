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

    modules = {
        k: mod(k)
        for k in ("homeassistant", "homeassistant.helpers", "homeassistant.util")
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
    }.items():
        key = "homeassistant." + name
        modules[key] = mod(key, **symbols)
    with patch.dict(sys.modules, modules):
        yield importlib.import_module(PKG + ".runtime")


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
        module = self.enterContext(adapters())
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=4))
        self.cfg = profile()
        self.calls = []
        self.states = {}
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
        self.assertEqual((await manager.apply("r", rule))["phase"], "waiting")
        manager.since["r"] -= 121
        self.assertEqual((await manager.apply("r", rule))["phase"], "away")
        self.assertEqual(self.calls[-1][2]["temperature"], 18)
        self.state("climate.trv", "off")
        self.assertEqual(
            (await manager.apply("r", {**rule, "people": []}))["output"], "paused"
        )
        self.assertEqual(len(self.calls), 2)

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
        self.states["sensor.room"].last_updated -= timedelta(hours=2)
        report = await manager.apply("r", rule)
        self.assertEqual(report["radiator_control"], "fallback")
        self.assertEqual(self.calls[-1][2]["temperature"], 23)
        self.states["climate.trv"].state = "auto"
        await manager.apply("r", rule)
        self.assertEqual(len(self.calls), 2)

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
