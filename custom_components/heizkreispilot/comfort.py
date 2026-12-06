"""Room setpoint profiles shared by native room thermostats and external TRVs."""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import logging
import math
import time

from homeassistant.const import UnitOfTemperature
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.core import callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util.unit_conversion import TemperatureConverter

from .radiator import Radiator

_LOGGER = logging.getLogger(__name__)
# Rule inputs that change the target. A change is evaluated after a short pause,
# so a flapping contact cannot send a setpoint on every edge.
INPUTS = ("home_signal", "guest", "manual", "manual_value", "device", "schedule")
SETTLE_SECONDS = 2


def presence(rule, states, now, since):
    """Require continuous, known absence before lowering the room target."""
    if not states:
        return "fixed", None
    if "home" in states:
        return "home", None
    if any(s in (None, "", "unknown", "unavailable") for s in states):
        return "unknown", None
    since = now if since is None else since
    if now - since < 60 * rule.get("delay", 30):
        return "waiting", since
    return "away", since


def in_window(clock, start, end):
    return start <= clock < end if start < end else clock >= start or clock < end


class ComfortProfiles:
    def __init__(self, runtime):
        self.rt = runtime
        self.rules = runtime.profile.get("comfort", {})
        self.since = {}
        self.last = {}
        self.last_phase = {}
        self.open_since = {}
        self.boost_end = {}
        self.radiator = Radiator(runtime)
        self.lock = asyncio.Lock()
        self.again = False
        self.pending = None

    def inputs(self):
        ids = set()
        for rule in self.rules.values():
            ids.update(rule.get("people", ()))
            ids.update(rule.get("windows", ()))
            ids.update(rule[f] for f in INPUTS if rule.get(f))
            if rule.get("reference") and rule["reference"] != rule["target"]:
                ids.add(rule["reference"])
        return ids

    def start(self):
        if not self.rules:
            return
        hass = self.rt.hass
        self.rt.unsubs.append(
            async_track_time_interval(hass, self.update, timedelta(seconds=15))
        )
        triggers = {rule["boost"] for rule in self.rules.values() if rule.get("boost")}
        if triggers:
            self.rt.unsubs.append(
                async_track_state_change_event(hass, list(triggers), self.on_boost)
            )
        if inputs := self.inputs():
            self.rt.unsubs.append(
                async_track_state_change_event(hass, list(inputs), self.request_update)
            )
        self.request_update()

    @callback
    def request_update(self, event=None):
        """Evaluate all profiles soon, coalescing bursts of input changes."""
        if self.pending is None and not self.rt.stopping:
            self.pending = async_call_later(
                self.rt.hass, SETTLE_SECONDS, self._requested
            )

    async def _requested(self, _now):
        self.pending = None
        await self.update(None)

    @callback
    def on_boost(self, event):
        old = event.data["old_state"]
        new = event.data["new_state"]
        if not old or not new or old.state != "off" or new.state != "on":
            return
        if new.attributes.get("restored"):
            return
        for key, rule in self.rules.items():
            if rule.get("boost") == new.entity_id:
                self.boost_end[key] = time.time() + 60 * rule["boost_minutes"]
        self.request_update()

    def read(self, entity_id):
        state = self.rt.hass.states.get(entity_id) if entity_id else None
        return state if state and not state.attributes.get("restored") else None

    def signal_state(self, entity_id):
        state = self.read(entity_id)
        return state.state if state else None

    def native_target(self, key, rule):
        people = [self.signal_state(p) for p in rule.get("people", [])]
        if rule.get("home_signal"):
            signal = self.signal_state(rule["home_signal"])
            people.append({"on": "home", "off": "not_home"}.get(signal))
        guest = self.signal_state(rule.get("guest"))
        if guest == "on":
            people.append("home")
        elif people and rule.get("guest") and guest != "off":
            people.append(None)
        now = time.monotonic()
        phase, self.since[key] = presence(rule, people, now, self.since.get(key))
        if guest == "on":
            phase = "guest"

        boost_end = self.boost_end.get(key, 0)
        remaining = boost_end - time.time()
        boost_report = {}
        if remaining > 0:
            boost_report = {
                "boost_ends_at": datetime.fromtimestamp(
                    boost_end, timezone.utc
                ).isoformat(),
                "boost_remaining_minutes": math.ceil(remaining / 60),
            }
        else:
            self.boost_end.pop(key, None)

        windows = [self.signal_state(w) for w in rule.get("windows", [])]
        if "on" in windows:
            since = self.open_since.setdefault(key, now)
            if now - since >= 60 * rule.get("window_minutes", 1):
                return "window", rule["window_temp"], boost_report
        else:
            self.open_since.pop(key, None)
        if remaining > 0:
            return "boost", rule["boost_temp"], boost_report
        if self.signal_state(rule.get("manual")) == "on":
            try:
                target = float(self.signal_state(rule["manual_value"]))
            except (TypeError, ValueError):
                return "manual_unavailable", None, {}
            return (
                ("manual", target, {})
                if 5 <= target <= 35
                else ("manual_unavailable", None, {})
            )
        if phase in ("unknown", "waiting"):
            return phase, None, {}
        if phase == "away":
            return phase, rule["away"], {}
        if self.signal_state(rule.get("device")) == "on":
            start = rule.get("device_start")
            clock = datetime.now(ZoneInfo(self.rt.hass.config.time_zone)).strftime(
                "%H:%M"
            )
            if not start or in_window(clock, start, rule["device_end"]):
                return "device", rule["device_temp"], {}
        schedule = self.read(rule.get("schedule"))
        if schedule and schedule.state == "on":
            target = schedule.attributes.get("temperature")
            if type(target) not in (int, float) or not 5 <= target <= 35:
                target = rule["scheduled"]
            return "schedule", target, {}
        return phase, rule["home"], {}

    async def stop(self):
        if self.pending is not None:
            self.pending()
            self.pending = None
        async with self.lock:
            pass

    async def update(self, _now=None):
        if self.rt.stopping:
            return
        if self.lock.locked():
            # Re-evaluate once the running pass is done instead of dropping the change.
            self.again = True
            return
        async with self.lock:
            self.again = True
            while self.again and not self.rt.stopping:
                self.again = False
                await self.evaluate()

    async def evaluate(self):
        for key, rule in self.rules.items():
            if self.rt.stopping:
                return
            try:
                report = await self.apply(key, rule)
            except Exception:
                _LOGGER.exception("Setpoint profile failed for %s", rule["target"])
                report = {"phase": "error"}
            signal = "comfort_" + key
            if self.rt.reports.get(signal) != report:
                self.rt.reports[signal] = report
                async_dispatcher_send(self.rt.hass, self.rt.signal(signal))

    async def apply(self, key, rule):
        hass = self.rt.hass
        report = {"thermostat": rule["target"]}
        reference = rule.get("reference")
        if reference:
            source = hass.states.get(reference)
            if (
                not source
                or source.attributes.get("restored")
                or source.state not in ("heat", "auto")
            ):
                return dict(report, phase="source_paused")
            reading = source.attributes.get("temperature")
            if not isinstance(reading, (float, int)) or not math.isfinite(reading):
                return dict(report, phase="source_unavailable")
            target = TemperatureConverter.convert(
                reading, hass.config.units.temperature_unit, UnitOfTemperature.CELSIUS
            )
            if not 5 <= target <= 35:
                return dict(report, phase="source_unavailable")
            report.update(phase="external", target_celsius=target)
            if reference == rule["target"]:
                return dict(report, output="managed_externally")
        else:
            phase, target, details = self.native_target(key, rule)
            report.update(phase=phase, **details)
        report["target_celsius"] = target
        state = hass.states.get(rule["target"])
        radiator = rule.get("radiator")
        if radiator:
            target, diagnostic = await self.radiator.evaluate(
                radiator, state, target, report["phase"]
            )
            report.update(diagnostic)
            if diagnostic["radiator_control"] in ("paused", "sensor_switch"):
                self.last.pop(key, None)
                return dict(report, output="paused")
        if target is None or not self.rt.active:
            return report
        if (
            not state
            or state.state not in ("heat", "auto")
            or state.attributes.get("restored")
        ):
            self.last.pop(key, None)
            return dict(report, output="paused")
        unit = hass.config.units.temperature_unit
        value = TemperatureConverter.convert(target, UnitOfTemperature.CELSIUS, unit)
        attrs = state.attributes
        minimum = attrs.get("min_temp", value)
        maximum = attrs.get("max_temp", value)
        if radiator:
            value = max(minimum, min(maximum, value))
        elif not minimum <= value <= maximum:
            return dict(report, output="outside_device_range")
        step = attrs.get("target_temp_step")
        if isinstance(step, (float, int)) and step > 0:
            base = attrs.get("min_temp", 0)
            value = round(base + round((value - base) / step) * step, 4)
            if radiator:
                value = max(minimum, min(maximum, value))
        if radiator:
            report["radiator_command_celsius"] = round(
                TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS), 2
            )
        actual = attrs.get("temperature")
        if not isinstance(actual, (float, int)) or not math.isfinite(actual):
            return dict(report, output="unavailable")
        if abs(actual - value) > 0.001:
            previous, when = self.last.get(key, (None, 0))
            now = time.monotonic()
            if radiator:
                last_phase = self.last_phase.get(key)
                bypass = (
                    report["phase"] == "window"
                    or report["radiator_control"] == "fallback"
                )
                if (
                    previous != value
                    and last_phase == (report["phase"], report["radiator_control"])
                    and not bypass
                    and now - when < 60
                ):
                    return dict(report, output="rate_limited")
                self.last_phase[key] = (report["phase"], report["radiator_control"])
            if previous != value or now - when >= 120:
                self.last[key] = value, now
                await hass.services.async_call(
                    "climate",
                    "set_temperature",
                    {"entity_id": rule["target"], "temperature": value},
                    blocking=True,
                )
            return dict(report, output="awaiting_feedback")
        return dict(report, output="confirmed")
