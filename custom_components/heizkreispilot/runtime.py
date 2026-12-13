"""HA event-loop boundary. Each pump has its own queue so a slow BLE write cannot block a valve."""

import asyncio
from datetime import timedelta
import logging
import math
from pathlib import Path
import time

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util.unit_conversion import TemperatureConverter

from .layout import DOMAIN, input_ids, room_valves, valves_for
from .plant import Plant
from .comfort import ComfortProfiles
from . import legacy

_LOGGER = logging.getLogger(__name__)
# Learned models, pulse state and logs of every installation, one folder per entry.
DATA_DIR = "heizkreispilot_data"


def celsius(value, unit):
    if value is None or unit not in TemperatureConverter.VALID_UNITS:
        return None
    try:
        converted = TemperatureConverter.convert(
            float(value), unit, UnitOfTemperature.CELSIUS
        )
        return converted if math.isfinite(converted) else None
    except (TypeError, ValueError):
        return None


def room_thermostats(hass, entry, profile):
    """Room by the thermostat that carries its setpoint.

    A profile for that thermostat belongs to the room: the dialog shows both
    together, and the profile sensors sit on the room's device."""
    registry = er.async_get(hass)
    found = {}
    for key, room in profile["rooms"].items():
        target = room.get("source") or registry.async_get_entity_id(
            "climate", DOMAIN, f"{entry.entry_id}_room_{key}_climate"
        )
        if target:
            found[target] = key
    return found


class Lane:
    def __init__(self, runtime, pump_key):
        self.runtime = runtime
        self.key = pump_key
        self.lock = asyncio.Lock()
        self.pending = False
        self.dirty = False
        self.due = 0
        self.plant = Plant(
            runtime.profile,
            runtime.active,
            runtime.hass.config.time_zone,
            self.service,
            runtime.root,
            pump_key,
        )

    def service(self, service, data):
        coro = self.runtime.async_service(self.key, service, data)
        return asyncio.run_coroutine_threadsafe(coro, self.runtime.hass.loop).result()

    def process(self, snapshot, initial):
        if initial:
            self.plant.start(snapshot)
        self.plant.update(snapshot)
        return self.plant.report(), min(
            (v[0] for v in self.plant.timers.values()), default=float("inf")
        )

    async def run(self, initial=False):
        async with self.lock:
            self.pending = False
            if self.runtime.stopping:
                return
            self.dirty = False
            work = self.runtime.hass.async_add_executor_job(
                self.process, self.runtime.snapshot(), initial
            )
            try:
                updates, self.due = await asyncio.shield(work)
            except asyncio.CancelledError:
                # Closing a lane must never race a still-running executor job.
                await work
                raise
            if self.dirty:
                self.due = 0
            if self.runtime.stopping:
                return
            for key, report in updates.items():
                if self.runtime.reports.get(key) != report:
                    self.runtime.reports[key] = report
                    async_dispatcher_send(self.runtime.hass, self.runtime.signal(key))


class Runtime:
    def __init__(self, hass, entry):
        self.hass, self.entry = hass, entry
        self.profile = entry.options.get("profile", entry.data["profile"])
        self.active = bool(entry.options.get("active", False))
        self.root = Path(hass.config.path(DATA_DIR, entry.entry_id))
        self.ids = input_ids(self.profile)
        self.temps = {r["sensor"] for r in self.profile["rooms"].values()} | {
            self.profile.get("outdoor"),
            self.profile.get("flow"),
        }
        self.sources = {r.get("source") for r in self.profile["rooms"].values()}
        self.controls = {}
        self.reports = {}
        self.stopping = False
        self.running = False
        self.lanes = [Lane(self, None)] + [Lane(self, k) for k in self.profile["pumps"]]
        self.unsubs = []
        self.stop_listener = None
        self.issues = {}
        self.comfort = ComfortProfiles(self)

    def signal(self, key):
        return f"{DOMAIN}_{self.entry.entry_id}_{key}"

    def adopt(self, profile, active):
        """Take changed values of the room rules over while everything runs.

        False when the change needs a new start: rooms, pumps, the operating
        mode, or anything that adds, removes or renames an entity."""
        if active != self.active or not self.running or self.stopping:
            return False

        def rest(data):
            return {k: v for k, v in data.items() if k != "comfort"}

        def shape(rule):
            return (
                rule["name"],
                rule["target"],
                rule.get("reference"),
                bool(rule.get("boost")),
                bool(rule.get("override_minutes")),
                rule.get("radiator"),
            )

        before, after = self.profile.get("comfort", {}), profile.get("comfort", {})
        if (
            rest(profile) != rest(self.profile)
            or list(before) != list(after)
            or any(shape(after[key]) != shape(before[key]) for key in after)
        ):
            return False
        self.profile = profile
        self.comfort.adopt(after)
        return True

    def sync_issue(
        self,
        issue_id,
        key=None,
        placeholders=None,
        severity="warning",
        persistent=False,
    ):
        """Create (with a translation key) or delete a repair issue on change only.

        A persistent issue is still shown after an HA restart."""
        wanted = key and (key, tuple(sorted((placeholders or {}).items())), severity)
        if self.issues.get(issue_id) == wanted or not (
            wanted or issue_id in self.issues
        ):
            return
        self.issues[issue_id] = wanted
        if not wanted:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            is_persistent=persistent,
            severity=ir.IssueSeverity(severity),
            translation_key=key,
            translation_placeholders=placeholders,
            config_entry_id=self.entry.entry_id,
        )

    def sync_alarm(self, pump_key, alarm, message):
        """Raise or clear the repair issue of an alarm of the controllers."""
        if alarm.startswith("fbh_pumpe_"):
            kind = "pump_" + alarm.removeprefix("fbh_pumpe_")
        elif alarm.endswith(("_sensor", "_cold")):
            kind = alarm.rsplit("_", 1)[1]
        else:
            kind = "valve"
        issue_id = f"alarm_{pump_key or 'heating'}_{alarm}"
        if message is None:
            self.sync_issue(issue_id)
        else:
            self.sync_issue(
                issue_id,
                "alarm_" + kind,
                {"message": message},
                "warning" if kind == "cold" else "error",
                # A restart does not repair anything: the alarm stays until its
                # controller sees the cause gone.
                persistent=True,
            )

    def alarm_ids(self, always=False):
        """Alarms the present installation can raise; only active control does."""
        if not self.active and not always:
            return set()
        found = set()
        for key, room in self.profile["rooms"].items():
            found.update(
                f"alarm_heating_fbh_{key}_{kind}" for kind in ("sensor", "cold")
            )
            found.update(
                "alarm_heating_fbh_valve_" + valve.split(".", 1)[-1]
                for valve in room_valves(room)
            )
        for key, pump in self.profile["pumps"].items():
            if pump["kind"] == "pressure":
                found.update(
                    f"alarm_{key}_fbh_pumpe_{kind}" for kind in ("unreachable", "write")
                )
        return found

    def prune_issues(self):
        """Forget issues of rules and valves that are no longer configured."""
        possible = {
            kind + k
            for k in self.profile.get("comfort", {})
            for kind in ("device_program_", "setpoint_rejected_")
        }
        possible.update(
            "actuator_conflict_" + valve.split(".", 1)[1]
            for r in self.profile["rooms"].values()
            for valve in room_valves(r)
        )
        # An alarm that is still due is raised again by its controller, which
        # also clears one that stays quiet after a reload.
        possible.update(self.alarm_ids())
        for domain, issue_id in list(ir.async_get(self.hass).issues):
            if domain != DOMAIN:
                continue
            self.issues[issue_id] = "?"
            if issue_id not in possible:
                self.sync_issue(issue_id)

    @callback
    def check_conflicts(self, _now=None):
        found = legacy.conflicts(self.hass, self.profile)
        for room in self.profile["rooms"].values():
            for valve in room_valves(room):
                issue_id = "actuator_conflict_" + valve.split(".", 1)[1]
                if valve in found:
                    self.sync_issue(
                        issue_id,
                        "actuator_conflict",
                        {
                            "room": room["name"],
                            "valve": valve,
                            "thermostats": ", ".join(found[valve]),
                        },
                        "error" if self.active else "warning",
                    )
                else:
                    self.sync_issue(issue_id)

    def snapshot(self):
        result = {}
        for key in self.ids:
            s = self.hass.states.get(key)
            if s is None or s.attributes.get("restored"):
                continue
            value = s.state
            attrs = {}
            if key in self.temps:
                value = celsius(value, s.attributes.get("unit_of_measurement"))
                value = "unavailable" if value is None else str(value)
            if key in self.sources:
                attrs["temperature"] = celsius(
                    s.attributes.get("temperature"),
                    self.hass.config.units.temperature_unit,
                )
            result[key] = dict(
                state=value,
                attributes=attrs,
                last_changed=s.last_changed.isoformat(),
                last_updated=s.last_updated.isoformat(),
                # Also moves when a sensor repeats an unchanged value.
                last_reported=getattr(s, "last_reported", s.last_updated).isoformat(),
            )
        for key, (mode, target) in self.controls.items():
            result["local." + key] = dict(
                state=mode, attributes={"temperature": target}
            )
        return result

    @callback
    def wake(self, event=None):
        if not self.running or self.stopping:
            return
        for lane in self.lanes:
            if event is not None:
                lane.dirty = True
                lane.due = 0
            if (
                not lane.pending
                and not lane.lock.locked()
                and time.monotonic() >= lane.due
            ):
                lane.pending = True
                self.entry.async_create_background_task(
                    self.hass, lane.run(), "FBH update"
                )

    async def start(self):
        if self.ids:
            self.unsubs.append(
                async_track_state_change_event(self.hass, list(self.ids), self.wake)
            )
        self.unsubs.append(
            async_track_time_interval(self.hass, self._timer, timedelta(seconds=1))
        )
        self.stop_listener = self.hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._ha_stop
        )
        self.prune_issues()
        self.check_conflicts()
        self.unsubs.append(
            async_track_time_interval(
                self.hass, self.check_conflicts, timedelta(minutes=1)
            )
        )
        for lane in self.lanes:
            await lane.run(initial=True)
        self.running = True
        await self.comfort.load()
        self.comfort.start()
        self.wake(True)

    @callback
    def _timer(self, now):
        self.wake()

    async def _ha_stop(self, event):
        # HA has already removed this one-time listener. Removing it again logs an error.
        self.stop_listener = None
        await self.stop()

    async def async_service(self, pump_key, service, data):
        if self.stopping or not self.active:
            raise RuntimeError("Output disabled")
        domain, name = service.split("/")
        key = data.get("entity_id")
        if domain == "persistent_notification":
            # Alarms are repair issues: all in one place, and each one leaves
            # with its cause.
            self.sync_alarm(pump_key, data["notification_id"], data.get("message"))
            return True
        if pump_key is not None:
            p = self.profile["pumps"][pump_key]
            if key != p["entity"]:
                raise ValueError("Wrong pump binding")
            if p["kind"] == "pressure":
                snap = self.snapshot()
                if any(
                    snap.get(p[f], {}).get("state", "").casefold()
                    != p[f + "_value"].casefold()
                    for f in ("mode", "control")
                ):
                    raise ValueError("Pump mode changed")
                entity = self.hass.states.get(key)
                if (
                    service != "number/set_value"
                    or entity is None
                    or entity.attributes.get("unit_of_measurement") != "m"
                ):
                    raise ValueError(
                        "Pressure setpoint requires a number entity in metres"
                    )
                value = data["value"]
                if (
                    not max(p["head_min"], float(entity.attributes["min"]))
                    <= value
                    <= min(p["head_max"], float(entity.attributes["max"]))
                ):
                    raise ValueError("Pressure setpoint outside limits")
            elif service == "switch/turn_on":
                snap = self.snapshot()
                opened = any(
                    snap.get(v, {}).get("state") == "on"
                    and time.time() - self.hass.states.get(v).last_changed.timestamp()
                    >= p["delay"]
                    for v in valves_for(self.profile, p)
                )
                if not opened:
                    raise ValueError("No open valve")
        elif service in ("switch/turn_on", "homematicip_local/switch_set_on_time"):
            snap = self.snapshot()
            room_key, room = next(
                (k, r)
                for k, r in self.profile["rooms"].items()
                if key in room_valves(r)
            )
            intent = snap.get(room.get("source") or "local." + room_key, {})
            if intent.get("state") not in ("auto", "heat") or snap.get(key, {}).get(
                "state"
            ) not in ("on", "off"):
                raise ValueError("Control or actuator unavailable")
            target = intent.get("attributes", {}).get("temperature")
            if target is None or not 5 <= target <= 35:
                raise ValueError("Invalid target")
            # Heating ahead of an expected rise may pass the present setpoint,
            # never the thermostat range.
            planner = self.lanes[0].plant.rooms.get(room_key)
            ahead = getattr(planner, "ceiling", None)
            limit = max(target, min(35.0, ahead)) if ahead is not None else target
            current = snap.get(room["sensor"], {}).get("state")
            if current not in (None, "unavailable", "unknown") and float(
                current
            ) >= limit + room.get("band", 0.25):
                raise ValueError("Room is already warm")
            # The valves of the room open together; each takes a place.
            own = room_valves(room)
            others = [
                valve
                for r in self.profile["rooms"].values()
                if r["circuit"] == room["circuit"] and r is not room
                for valve in room_valves(r)
            ]
            if (
                sum(snap.get(v, {}).get("state") != "off" for v in others) + len(own)
                > self.profile["circuits"][room["circuit"]]["limit"]
            ):
                raise ValueError("Circuit capacity reached")
        await self.hass.services.async_call(domain, name, data, blocking=True)
        return True

    async def stop(self):
        if self.stopping:
            return
        self.stopping = True
        await self.comfort.stop()
        if self.stop_listener is not None:
            self.stop_listener()
            self.stop_listener = None
        for unsub in self.unsubs:
            unsub()
        self.unsubs.clear()
        for lane in self.lanes:
            async with lane.lock:
                await self.hass.async_add_executor_job(lane.plant.close)
        if self.active:
            # Relay outputs have no hardware ON_TIME. Release them on orderly unload.
            switches = [
                p["entity"]
                for p in self.profile["pumps"].values()
                if p["kind"] == "relay"
            ]
            switches.extend(
                valve
                for r in self.profile["rooms"].values()
                if r["driver"] == "switch"
                for valve in room_valves(r)
            )
            for key in switches:
                try:
                    await self.hass.services.async_call(
                        "switch", "turn_off", {"entity_id": key}, blocking=True
                    )
                except Exception:
                    _LOGGER.exception("Could not release %s", key)
