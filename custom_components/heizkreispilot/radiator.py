"""Optional room-temperature feedback for setpoint-driven radiator thermostats."""

from datetime import datetime, timezone
import math
import time

from homeassistant.const import UnitOfTemperature
from homeassistant.util.unit_conversion import TemperatureConverter

CELSIUS = UnitOfTemperature.CELSIUS


def as_temperature(value, unit, low, high):
    if unit not in TemperatureConverter.VALID_UNITS:
        return None
    try:
        value = TemperatureConverter.convert(float(value), unit, CELSIUS)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and low <= value <= high else None


# Learned offset: K per K of room error and hour. A thermostat valve needs a
# remaining error to stay open, so without it the room settles below the setpoint.
LEARN_RATE = 1.0
LEARN_LIMIT = 2.0
# Learn near the setpoint only; a large error is a transition, not an offset.
LEARN_NEAR = 0.6
LEARN_QUIET = 0.05
# Setpoint minus head temperature at which a valve is surely closed or fully open.
VALVE_CLOSED, VALVE_OPEN = -1.0, 2.0


def valve_unmoved(head, current, wanted):
    """Whether a thermostat valve is closed, or fully open, at both setpoints."""
    return (
        max(current, wanted) <= head + VALVE_CLOSED
        or min(current, wanted) >= head + VALVE_OPEN
    )


def corrected_target(target, room, head, band, limit, learned=0.0):
    """Compensate the head temperature and close harder above the comfort band."""
    error = target - room
    outside = math.copysign(max(0, abs(error) - band), error)
    bias = 0 if outside == 0 else math.copysign(min(0.75, abs(outside) * 2), outside)
    correction = (head - room) + outside * 0.8 + bias + learned
    return target + max(-limit, min(limit, correction))


class Radiator:
    def __init__(self, runtime):
        self.runtime = runtime
        self.last_sync = {}
        self.last_attempt = {}
        # Profile key -> learned offset in K, and when it was last updated.
        self.offset = {}
        self.learned_at = {}

    def learn(self, key, target, room, head, limit):
        """Slowly shift the command until the room itself reaches the setpoint.

        Nothing is learned while the valve cannot follow: outside the correction
        limit, or when it is already closed or fully open."""
        now = time.monotonic()
        previous = self.learned_at.get(key)
        self.learned_at[key] = now
        value = self.offset.get(key, 0.0)
        if previous is None:
            return value
        seconds = min(now - previous, 120)
        error = target - room
        if seconds <= 0 or not LEARN_QUIET < abs(error) <= LEARN_NEAR:
            return value
        correction = (head - room) + value
        valve = error + value  # command minus head temperature inside the band
        if error > 0 and (correction >= limit or valve >= VALVE_OPEN):
            return value
        if error < 0 and (correction <= -limit or valve <= VALVE_CLOSED):
            return value
        bound = min(LEARN_LIMIT, limit)
        value += LEARN_RATE * error * seconds / 3600
        self.offset[key] = max(-bound, min(bound, value))
        return self.offset[key]

    def live_room(self, room, timeout):
        if not room or room.attributes.get("restored"):
            return None
        timestamp = getattr(room, "last_reported", room.last_updated)
        if (datetime.now(timezone.utc) - timestamp).total_seconds() > timeout * 60:
            return None
        return as_temperature(
            room.state, room.attributes.get("unit_of_measurement"), -10, 55
        )

    async def evaluate(self, settings, state, nominal, phase, key=None):
        hass = self.runtime.hass
        room = self.live_room(
            hass.states.get(settings["sensor"]), settings.get("timeout", 180)
        )
        if not state or state.state != "heat" or state.attributes.get("restored"):
            self.learned_at.pop(key, None)
            return nominal, {
                "radiator_control": "paused",
                "radiator_room_celsius": room,
            }
        feed = await self.sync(settings, room) if settings.get("input") else None
        head = as_temperature(
            state.attributes.get("current_temperature"),
            hass.config.units.temperature_unit,
            -10,
            65,
        )
        mode = "fallback"
        command = nominal
        learned = self.offset.get(key, 0.0)
        if phase == "window":
            mode = "window"
        elif nominal is not None and room is not None and head is not None:
            if self.runtime.active and feed == "awaiting_external":
                mode = "sensor_switch"
            else:
                limit = settings.get("limit", 3)
                if self.runtime.active:
                    # Without commands the room does not answer the offset.
                    learned = self.learn(key, nominal, room, head, limit)
                command = corrected_target(
                    nominal, room, head, settings.get("band", 0.25), limit, learned
                )
                mode = "correction"
        if mode != "correction":
            self.learned_at.pop(key, None)  # no learning across an interruption
        result = {
            "radiator_control": mode,
            "radiator_room_celsius": room,
            "radiator_head_celsius": head,
            "radiator_command_celsius": round(command, 2)
            if command is not None
            else None,
            "radiator_offset_celsius": round(learned, 1),
        }
        if feed:
            result["radiator_sensor_feed"] = feed
        return command, result

    async def sync(self, settings, room):
        """Refresh an Aqara-compatible external sensor, then select it."""
        hass = self.runtime.hass
        selector, input_id = settings["selector"], settings["input"]
        select = hass.states.get(selector)
        number = hass.states.get(input_id)
        if (
            not select
            or select.attributes.get("restored")
            or select.state not in ("internal", "external")
        ):
            return "selector_unavailable"
        if not self.runtime.active:
            return "would_use_internal" if room is None else "would_use_external"
        now = time.monotonic()
        if room is None:
            self.last_sync.pop(input_id, None)
            if select.state == "external" and self.may_attempt(
                selector, now, "internal"
            ):
                await hass.services.async_call(
                    "select",
                    "select_option",
                    {"entity_id": selector, "option": "internal"},
                    blocking=True,
                )
            return "internal_fallback"
        if (
            not number
            or number.attributes.get("restored")
            or number.state == "unavailable"
        ):
            return "input_unavailable"
        unit = number.attributes.get("unit_of_measurement") or CELSIUS
        if unit not in TemperatureConverter.VALID_UNITS:
            return "input_unavailable"
        value = round(TemperatureConverter.convert(room, CELSIUS, unit), 1)
        try:
            matches = abs(float(number.state) - value) < 0.21
        except (ValueError, TypeError):
            matches = False
        previous, sent_at = self.last_sync.get(input_id, (None, float("-inf")))
        if not matches or previous is None or now - sent_at >= 1800:
            if now - sent_at >= 120 and self.may_attempt(input_id, now, "temperature"):
                await hass.services.async_call(
                    "number",
                    "set_value",
                    {"entity_id": input_id, "value": value},
                    blocking=True,
                )
                self.last_sync[input_id] = value, now
        if select.state == "internal":
            if (
                matches
                and input_id in self.last_sync
                and self.may_attempt(selector, now, "external")
            ):
                await hass.services.async_call(
                    "select",
                    "select_option",
                    {"entity_id": selector, "option": "external"},
                    blocking=True,
                )
            return "awaiting_external"
        return "external" if matches else "external_unconfirmed"

    def may_attempt(self, entity_id, now, intention):
        previous, when = self.last_attempt.get(entity_id, (None, float("-inf")))
        if previous == intention and now - when < 60:
            return False
        self.last_attempt[entity_id] = intention, now
        return True
