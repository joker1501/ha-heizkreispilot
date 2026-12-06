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
            async_track_state_change_event=lambda *a: lambda: None,
            async_track_time_interval=lambda *a: lambda: None,
        ),
        "util.unit_conversion": dict(TemperatureConverter=Temperature),
    }.items():
        key = "homeassistant." + name
        modules[key] = mod(key, **symbols)
    with patch.dict(sys.modules, modules):
        yield importlib.import_module(PKG + ".runtime")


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
        )
        self.hass.async_add_executor_job = lambda f, *args: self.loop.run_in_executor(
            self.pool, f, *args
        )
        self.entry = types.SimpleNamespace(
            data={"profile": self.cfg}, options={"active": True}, entry_id="test"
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
