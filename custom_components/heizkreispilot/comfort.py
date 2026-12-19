"""Room setpoint profiles shared by native room thermostats and external TRVs."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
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

from .layout import BOOST_MAX_MINUTES, BOOST_MINUTES, DAYS, HOLD_MINUTES
from .radiator import Radiator, valve_unmoved

_LOGGER = logging.getLogger(__name__)
# Rule inputs that change the target. A change is evaluated after a short pause,
# so a flapping contact cannot send a setpoint on every edge.
INPUTS = ("home_signal", "guest", "manual", "manual_value", "device", "schedule")
SETTLE_SECONDS = 2
# Presets that hand the setpoint to the device's own weekly program.
PROGRAM_PRESETS = ("auto", "schedule", "program")
STATE_FILE = "comfort.json"
# A slow thermostat may report an earlier command after a newer one was sent.
SENT_MEMORY = 900
# A thermostat that needed this many repeated commands within the window does
# not keep the setpoint: it drops it or returns to another value.
REJECT_WINDOW = 900
REJECT_REPEATS = 3
# A corrected radiator command follows the room reading. Battery valves move on
# every new setpoint: seconds between two corrections, and the share of a
# setpoint step the wanted value must leave the last command by.
RADIATOR_INTERVAL = 180
STEP_HOLD = 0.7


def presence(rule, states, now, since, changed=None):
    """Require known absence for the whole delay before lowering the room target.

    Times are wall-clock seconds. `changed` is when the signals became absent as
    far as HA knows; it starts the delay if no start is known, so a reload does
    not begin to wait again. An unknown signal neither lowers nor restarts."""
    if not states:
        return "fixed", None
    if "home" in states:
        return "home", None
    if any(s in (None, "", "unknown", "unavailable") for s in states):
        return "unknown", since
    if since is None:
        since = now if changed is None else min(now, changed)
    if now - since < 60 * rule.get("delay", 30):
        return "waiting", since
    return "away", since


def in_window(clock, start, end):
    return start <= clock < end if start < end else clock >= start or clock < end


def device_on(entity_id, state):
    """Whether the device of a rule runs. A player is on unless it is off."""
    if entity_id and entity_id.startswith("media_player."):
        return state not in (None, "off", "standby", "unavailable", "unknown")
    return state == "on"


def active_slot(slots, now):
    """First matching time window. Days refer to the start, also past midnight."""
    clock = now.strftime("%H:%M")
    day, before = DAYS[now.weekday()], DAYS[now.weekday() - 1]
    for item in slots or ():
        if item["start"] < item["end"]:
            if day in item["days"] and item["start"] <= clock < item["end"]:
                return item
        elif (day in item["days"] and clock >= item["start"]) or (
            before in item["days"] and clock < item["end"]
        ):
            return item
    return None


def device_program(state):
    """The thermostat follows its own weekly program (auto mode or program preset)."""
    if state is None or state.attributes.get("restored"):
        return False
    if state.state == "auto":
        return True
    preset = str(state.attributes.get("preset_mode") or "").casefold()
    return preset in PROGRAM_PRESETS or preset.startswith("week_program")


def boost_temp(rule):
    """Target of a boost; without an own value clearly above the home target."""
    return rule.get("boost_temp", min(35.0, rule["home"] + 2))


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


class ComfortProfiles:
    def __init__(self, runtime):
        self.rt = runtime
        self.rules = runtime.profile.get("comfort", {})
        self.since = {}
        self.last = {}
        self.last_phase = {}
        self.open_since = {}
        self.boost_end = {}
        # Manual change at the thermostat: key -> (°C, wall-clock end).
        self.override = {}
        # Of these the ones chosen in the card: held also without a hold time.
        self.chosen = set()
        self.seen = {}
        self.sent = {}
        self.forced = {}
        self.repeats = {}
        self.dirty = False
        self.radiator = Radiator(runtime)
        self.saved_offset = {}
        self.lock = asyncio.Lock()
        self.again = False
        self.pending = None
        self.unsubs = []

    def inputs(self):
        ids = set()
        for rule in self.rules.values():
            ids.update(rule.get("people", ()))
            ids.update(rule.get("windows", ()))
            ids.update(rule[f] for f in INPUTS if rule.get(f))
            if rule.get("reference") and rule["reference"] != rule["target"]:
                ids.add(rule["reference"])
        return ids

    async def load(self):
        """Restore running overrides, so a restart does not end them early."""
        path = self.rt.root / STATE_FILE

        def read():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}

        data = await self.rt.hass.async_add_executor_job(read)
        saved = data.get("override") if isinstance(data, dict) else None
        now = time.time()
        for key, item in (saved if isinstance(saved, dict) else {}).items():
            minutes = self.rules.get(key, {}).get("override_minutes", 0)
            try:
                value, until = float(item["value"]), float(item["until"])
            except (KeyError, TypeError, ValueError):
                continue
            chosen = item.get("chosen") is True and key in self.rules
            if chosen and not minutes:
                minutes = HOLD_MINUTES
            if minutes and 5 <= value <= 35 and now < until <= now + 60 * minutes:
                self.override[key] = (value, until)
                if chosen:
                    self.chosen.add(key)
        boost = data.get("boost") if isinstance(data, dict) else None
        for key, until in (boost if isinstance(boost, dict) else {}).items():
            # A running boost outlasts a reload or restart.
            if (
                key in self.rules
                and type(until) in (int, float)
                and now < until <= now + 60 * BOOST_MAX_MINUTES
            ):
                self.boost_end[key] = float(until)
        absent = data.get("absent") if isinstance(data, dict) else None
        for key, value in (absent if isinstance(absent, dict) else {}).items():
            # The absence began before the restart; the delay does not start again.
            if key in self.rules and type(value) in (int, float) and value > 0:
                self.since[key] = min(now, float(value))
        learned = data.get("radiator") if isinstance(data, dict) else None
        for key, value in (learned if isinstance(learned, dict) else {}).items():
            if (
                self.rules.get(key, {}).get("radiator")
                and isinstance(value, (int, float))
                and abs(value) <= 2
            ):
                self.radiator.offset[key] = self.saved_offset[key] = float(value)

    async def save(self):
        self.dirty = False
        path = self.rt.root / STATE_FILE
        self.saved_offset = {
            k: v for k, v in self.radiator.offset.items() if k in self.rules
        }
        data = {
            "override": {
                k: {"value": v, "until": u, "chosen": k in self.chosen}
                for k, (v, u) in self.override.items()
            },
            "radiator": self.saved_offset,
            "absent": self.since,
            "boost": self.boost_end,
        }

        def write():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(path)

        try:
            await self.rt.hass.async_add_executor_job(write)
        except OSError as exc:
            _LOGGER.warning("Could not save profile overrides: %s", exc)

    def start(self):
        if not self.rules:
            return
        hass = self.rt.hass
        self.rt.unsubs.append(
            async_track_time_interval(hass, self.update, timedelta(seconds=15))
        )
        self.listen()
        self.request_update()

    def listen(self):
        """Follow the signals the rules name."""
        hass = self.rt.hass
        for unsub in self.unsubs:
            unsub()
        self.unsubs.clear()
        triggers = {rule["boost"] for rule in self.rules.values() if rule.get("boost")}
        if triggers:
            self.unsubs.append(
                async_track_state_change_event(hass, list(triggers), self.on_boost)
            )
        if inputs := self.inputs():
            self.unsubs.append(
                async_track_state_change_event(hass, list(inputs), self.request_update)
            )

    def adopt(self, rules):
        """Take changed values of the same rules without a new start.

        What runs stays: a boost, a manual change, an absence, what a radiator
        has learned."""
        self.rules = rules
        self.listen()
        self.request_update()

    def boost(self, key, minutes=None):
        """Start a boost by hand; it replaces one that is running."""
        if minutes is None:
            minutes = self.rules[key].get("boost_minutes", BOOST_MINUTES)
        self.boost_end[key] = time.time() + 60 * min(minutes, BOOST_MAX_MINUTES)
        self.dirty = True
        self.request_update()

    def hold(self, key, value):
        """Keep a setpoint chosen in the card for a while, then follow the plan."""
        minutes = self.rules[key].get("override_minutes") or HOLD_MINUTES
        self.override[key] = (round(value, 2), time.time() + 60 * minutes)
        self.chosen.add(key)
        self.dirty = True
        self.request_update()

    def resume(self, key):
        """Back to the plan: end a boost and a setpoint changed by hand."""
        if self.boost_end.pop(key, None) or self.override.pop(key, None):
            self.dirty = True
        self.chosen.discard(key)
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
                self.dirty = True
        self.request_update()

    def read(self, entity_id):
        state = self.rt.hass.states.get(entity_id) if entity_id else None
        return state if state and not state.attributes.get("restored") else None

    def signal_state(self, entity_id):
        state = self.read(entity_id)
        return state.state if state else None

    def absent_since(self, rule):
        """Latest change of the presence signals, as wall-clock seconds."""
        ids = [*rule.get("people", ()), rule.get("home_signal"), rule.get("guest")]
        states = [self.read(i) for i in ids if i]
        return max((s.last_changed.timestamp() for s in states if s), default=None)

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
        known = self.since.get(key)
        changed = self.absent_since(rule) if known is None else None
        phase, since = presence(rule, people, time.time(), known, changed)
        if since != known:
            self.dirty = True  # an absence outlasts a restart
            if since is None:
                del self.since[key]
            else:
                self.since[key] = since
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
        elif self.boost_end.pop(key, None):
            self.dirty = True

        windows = [self.signal_state(w) for w in rule.get("windows", [])]
        if "on" in windows:
            since = self.open_since.setdefault(key, now)
            if now - since >= 60 * rule.get("window_minutes", 1):
                return "window", rule["window_temp"], boost_report
        else:
            self.open_since.pop(key, None)
        if remaining > 0:
            return "boost", boost_temp(rule), boost_report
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
        phase, target, details = self.planned(rule, phase)
        held = self.override.get(key)
        if held:
            value, until = held
            if (
                until <= time.time()
                or not (rule.get("override_minutes") or key in self.chosen)
                or (target is not None and abs(target - value) < 0.05)
            ):
                # Expired, disabled, or turned back to what the profile wants anyway.
                del self.override[key]
                self.chosen.discard(key)
                self.dirty = True
            else:
                return (
                    "override",
                    value,
                    {
                        "override_ends_at": iso(until),
                        "override_remaining_minutes": math.ceil(
                            (until - time.time()) / 60
                        ),
                    },
                )
        return phase, target, details

    def planned(self, rule, phase):
        """Target from presence, device, schedule or time windows."""
        if phase == "unknown":
            return phase, None, {}
        if phase == "away":
            return phase, rule["away"], {}
        if phase == "waiting":
            # Not lowered yet: the room keeps following its plan for being home.
            return phase, self.planned(rule, "home")[1], {}
        now = datetime.now(ZoneInfo(self.rt.hass.config.time_zone))
        device = rule.get("device")
        if device_on(device, self.signal_state(device)):
            start = rule.get("device_start")
            if not start or in_window(now.strftime("%H:%M"), start, rule["device_end"]):
                return "device", rule["device_temp"], {}
        schedule = self.read(rule.get("schedule"))
        if schedule and schedule.state == "on":
            target = schedule.attributes.get("temperature")
            if type(target) not in (int, float) or not 5 <= target <= 35:
                target = rule["scheduled"]
            return "schedule", target, {}
        if item := active_slot(rule.get("slots"), now):
            return "schedule", item["temperature"], {}
        return phase, rule["home"], {}

    def tolerance(self, state):
        step = state.attributes.get("target_temp_step")
        if isinstance(step, (int, float)) and 0 < step <= 5:
            return step / 2 + 0.001
        return 0.26  # unknown step: a device rounding to 0.5 °C

    def observe(self, key, rule, state):
        """Start an override when the thermostat setpoint changes without our command."""
        minutes = rule.get("override_minutes", 0)
        value = None
        if (
            minutes
            and state
            and not state.attributes.get("restored")
            and state.state in ("heat", "auto")
        ):
            value = state.attributes.get("temperature")
        if not isinstance(value, (float, int)) or not math.isfinite(value):
            self.seen.pop(key, None)
            return
        previous = self.seen.get(key)
        self.seen[key] = value
        if previous is None or abs(value - previous) <= 0.001:
            return
        tolerance = self.tolerance(state)
        if any(abs(value - sent) <= tolerance for sent, _ in self.sent.get(key, ())):
            return  # one of our own commands arriving
        target = TemperatureConverter.convert(
            value, self.rt.hass.config.units.temperature_unit, UnitOfTemperature.CELSIUS
        )
        if 5 <= target <= 35:
            self.override[key] = (round(target, 2), time.time() + 60 * minutes)
            self.chosen.discard(key)
            self.dirty = True
            _LOGGER.debug("%s changed at the thermostat to %s", rule["target"], target)

    async def check_program(self, key, rule, state):
        """Warn about, or in active control leave, the device's own weekly program."""
        level = rule.get("device_program", "warn")
        issue_id = "device_program_" + key
        if level == "ignore" or not device_program(state):
            self.forced.pop(key, None)
            self.rt.sync_issue(issue_id)
            return
        if level == "force_manual" and self.rt.active:
            now = time.monotonic()
            first, last = self.forced.get(key, (now, -math.inf))
            if now - last >= 120:
                self.forced[key] = (first, now)
                await self.leave_program(rule, state)
            if now - first < 300:
                return  # warn only if the device keeps its program
        self.rt.sync_issue(
            issue_id,
            "device_program",
            {"name": rule.get("name", rule["target"]), "thermostat": rule["target"]},
        )

    async def leave_program(self, rule, state):
        attrs = state.attributes
        if state.state == "auto" and "heat" in attrs.get("hvac_modes", []):
            service, data = "set_hvac_mode", {"hvac_mode": "heat"}
        else:
            presets = attrs.get("preset_modes") or []
            preset = next((p for p in ("manual", "none") if p in presets), None)
            if preset is None:
                return
            service, data = "set_preset_mode", {"preset_mode": preset}
        try:
            await self.rt.hass.services.async_call(
                "climate",
                service,
                {"entity_id": rule["target"], **data},
                blocking=True,
            )
        except Exception as exc:  # noqa: BLE001 - device errors must not stop profiles
            _LOGGER.warning(
                "Could not leave the program of %s: %s", rule["target"], exc
            )

    async def stop(self):
        if self.pending is not None:
            self.pending()
            self.pending = None
        for unsub in self.unsubs:
            unsub()
        self.unsubs.clear()
        async with self.lock:
            if self.dirty:
                # A boost started a moment ago must outlast the reload.
                await self.save()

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
            if self.dirty:
                await self.save()

    async def evaluate(self):
        for key, rule in self.rules.items():
            if self.rt.stopping:
                return
            try:
                report = await self.apply(key, rule)
            except Exception:
                _LOGGER.exception("Setpoint profile failed for %s", rule["target"])
                report = {"phase": "error"}
            self.check_rejected(key, rule, report.get("output"))
            signal = "comfort_" + key
            if self.rt.reports.get(signal) != report:
                self.rt.reports[signal] = report
                async_dispatcher_send(self.rt.hass, self.rt.signal(signal))

    def check_rejected(self, key, rule, output):
        """Tell when the thermostat keeps dropping the setpoint it is sent."""
        issue_id = "setpoint_rejected_" + key
        if output not in ("awaiting_feedback", "confirmed", "rate_limited"):
            self.repeats.pop(key, None)
            self.rt.sync_issue(issue_id)
            return
        now = time.monotonic()
        recent = [t for t in self.repeats.get(key, ()) if now - t < REJECT_WINDOW]
        self.repeats[key] = recent
        if len(recent) >= REJECT_REPEATS:
            self.rt.sync_issue(
                issue_id,
                "setpoint_rejected",
                {
                    "name": rule.get("name", rule["target"]),
                    "thermostat": rule["target"],
                },
            )
        elif not recent:
            self.rt.sync_issue(issue_id)

    async def apply(self, key, rule):
        hass = self.rt.hass
        report = {"thermostat": rule["target"]}
        reference = rule.get("reference")
        state = hass.states.get(rule["target"])
        if reference != rule["target"]:
            await self.check_program(key, rule, state)
            if device_program(state):
                report["device_program"] = True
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
            self.observe(key, rule, state)
            phase, target, details = self.native_target(key, rule)
            report.update(phase=phase, **details)
        report["target_celsius"] = nominal = target
        radiator = rule.get("radiator")
        if radiator:
            target, diagnostic = await self.radiator.evaluate(
                radiator, state, target, report["phase"], key
            )
            report.update(diagnostic)
            learned = self.radiator.offset.get(key, 0.0)
            if abs(learned - self.saved_offset.get(key, 0.0)) >= 0.1:
                self.dirty = True  # keep the learned offset across a restart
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
        context = None
        if radiator:
            context = (report["phase"], report["radiator_control"], nominal)
        if isinstance(step, (float, int)) and step > 0:
            base = attrs.get("min_temp", 0)
            wanted = value
            value = round(base + round((value - base) / step) * step, 4)
            if radiator:
                value = max(minimum, min(maximum, value))
                held = self.last.get(key, (None, 0))[0]
                if (
                    held is not None
                    and self.last_phase.get(key) == context
                    and minimum <= held <= maximum
                    and abs(wanted - held) < STEP_HOLD * step
                ):
                    # A value hovering between two steps keeps the last command.
                    value = held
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
                # A new setpoint, reason or control mode is sent at once.
                head = report.get("radiator_head_celsius")
                if (
                    self.last_phase.get(key) == context
                    and report["radiator_control"] == "correction"
                    and head is not None
                    and valve_unmoved(
                        head,
                        TemperatureConverter.convert(
                            actual, unit, UnitOfTemperature.CELSIUS
                        ),
                        report["radiator_command_celsius"],
                    )
                ):
                    # The valve stays closed, or fully open, either way: a
                    # correction that moves nothing is not sent to the device.
                    return dict(report, output="held")
                if (
                    previous != value
                    and self.last_phase.get(key) == context
                    and now - when < RADIATOR_INTERVAL
                ):
                    return dict(report, output="rate_limited")
                self.last_phase[key] = context
            if previous != value or now - when >= 120:
                if previous == value:
                    self.repeats.setdefault(key, []).append(now)
                self.last[key] = value, now
                self.sent[key] = [
                    (v, t) for v, t in self.sent.get(key, ()) if now - t < SENT_MEMORY
                ] + [(value, now)]
                await hass.services.async_call(
                    "climate",
                    "set_temperature",
                    {"entity_id": rule["target"], "temperature": value},
                    blocking=True,
                )
            return dict(report, output="awaiting_feedback")
        # Confirmed: any later change at the thermostat is someone else's.
        self.sent.pop(key, None)
        return dict(report, output="confirmed")
