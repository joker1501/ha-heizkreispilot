"""Room setpoint profiles shared by native room thermostats and external TRVs."""

import asyncio
from datetime import timedelta
import logging
import math
import time

from homeassistant.const import UnitOfTemperature
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util.unit_conversion import TemperatureConverter

_LOGGER = logging.getLogger(__name__)


def presence(rule, states, now, since):
    """Require continuous, known absence before lowering the room target."""
    if not rule.get("people"):
        return "fixed", None
    if "home" in states:
        return "home", None
    if any(s in (None, "", "unknown", "unavailable") for s in states):
        return "unknown", None
    since = now if since is None else since
    if now - since < 60 * rule.get("delay", 30):
        return "waiting", since
    return "away", since


class ComfortProfiles:
    def __init__(self, runtime):
        self.rt = runtime
        self.rules = runtime.profile.get("comfort", {})
        self.since = {}
        self.last = {}
        self.lock = asyncio.Lock()

    def start(self):
        if self.rules:
            self.rt.unsubs.append(
                async_track_time_interval(
                    self.rt.hass, self.update, timedelta(seconds=15)
                )
            )

    async def stop(self):
        async with self.lock:
            pass

    async def update(self, _now):
        if self.lock.locked() or self.rt.stopping:
            return
        async with self.lock:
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
        people = [hass.states.get(p) for p in rule.get("people", [])]
        states = [
            p.state if p and not p.attributes.get("restored") else None for p in people
        ]
        phase, self.since[key] = presence(
            rule, states, time.monotonic(), self.since.get(key)
        )
        report = {"phase": phase, "thermostat": rule["target"]}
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
        elif phase in ("unknown", "waiting"):
            return report
        else:
            target = rule["away" if phase == "away" else "home"]
        report["target_celsius"] = target
        if not self.rt.active:
            return report
        state = hass.states.get(rule["target"])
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
        if not attrs.get("min_temp", value) <= value <= attrs.get("max_temp", value):
            return dict(report, output="outside_device_range")
        step = attrs.get("target_temp_step")
        if isinstance(step, (float, int)) and step > 0:
            base = attrs.get("min_temp", 0)
            value = round(base + round((value - base) / step) * step, 4)
        actual = attrs.get("temperature")
        if not isinstance(actual, (float, int)) or not math.isfinite(actual):
            return dict(report, output="unavailable")
        if abs(actual - value) > 0.001:
            previous, when = self.last.get(key, (None, 0))
            now = time.monotonic()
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
