"""What the dashboard card needs from HA: the installation, saving, boost."""

from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import voluptuous as vol

from homeassistant.components import frontend, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import UnitOfTemperature
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.loader import async_get_integration
from homeassistant.util.unit_conversion import TemperatureConverter

from .config_flow import handover_error, validate_radiators
from .dashboard import change_pump, change_rule, change_setback, describe
from .layout import BOOST_MAX_MINUTES, DOMAIN, PLAN_FIELDS, validate
from .runtime import room_thermostats

CARD_URL = f"/{DOMAIN}/heizkreispilot-card.js"
CARD_FILE = Path(__file__).parent / "frontend" / "heizkreispilot-card.js"
SUBSCRIBERS = f"{DOMAIN}_subscribers"
RUNNING = f"{DOMAIN}_running"
OWN = {
    "decision": ("sensor", "room_{}_status"),
    "pump": ("sensor", "pump_{}_status"),
    "phase": ("sensor", "comfort_{}_phase"),
    "target": ("sensor", "comfort_{}_status"),
    "problem": ("binary_sensor", "hub_problem"),
}


def loaded(hass):
    """The running installation; there is one at most."""
    return hass.data.get(RUNNING)


def payload(hass, user):
    entry = loaded(hass)
    if entry is None:
        return {"loaded": False}
    registry = er.async_get(hass)
    runtime = entry.runtime_data

    def find(kind, key=None):
        domain, unique = OWN[kind]
        return registry.async_get_entity_id(
            domain, DOMAIN, f"{entry.entry_id}_{unique.format(key)}"
        )

    rooms = room_thermostats(hass, entry, runtime.profile)
    return {
        "loaded": True,
        "admin": bool(user and user.is_admin),
        "title": entry.title,
        **describe(runtime.profile, find, rooms, runtime.active),
    }


@callback
def publish(hass):
    """Tell every open card that the installation changed."""
    for send in list(hass.data.get(SUBSCRIBERS, ())):
        send()


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
@callback
def subscribe(hass, connection, msg):
    @callback
    def send():
        connection.send_message(
            websocket_api.event_message(msg["id"], payload(hass, connection.user))
        )

    subscribers = hass.data.setdefault(SUBSCRIBERS, set())
    subscribers.add(send)
    connection.subscriptions[msg["id"]] = lambda: subscribers.discard(send)
    connection.send_result(msg["id"])
    send()


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/save",
        vol.Optional("rooms"): {str: dict},
        vol.Optional("pumps"): {str: dict},
        vol.Optional("setback"): vol.Any(None, dict),
        vol.Optional("active"): bool,
        vol.Optional("handover"): bool,
    }
)
@websocket_api.require_admin
@callback
def save(hass, connection, msg):
    """Store what the card changed. Bindings are not among it."""
    entry = loaded(hass)
    if entry is None:
        connection.send_error(msg["id"], "not_loaded", "")
        return
    runtime = entry.runtime_data
    data = deepcopy(dict(runtime.profile))
    active = msg.get("active", runtime.active)
    try:
        if msg.get("rooms"):
            rules = data.setdefault("comfort", {})
            shown = {r["id"]: r for r in payload(hass, connection.user)["rooms"]}
            for ident, patch in msg["rooms"].items():
                room = shown.get(ident)
                if room is None or not room["climate"]:
                    raise ValueError("invalid_profile")
                if room["rule"] is None:
                    # The first rules of a room start from its thermostat.
                    rule = rules[uuid4().hex] = {
                        "name": room["name"],
                        "target": room["climate"],
                    }
                else:
                    rule = rules[room["rule"]]
                change_rule(rule, patch)
                for field in ("device", "boost"):
                    # What is chosen in the card has to exist.
                    chosen = patch.get(field)
                    if chosen and hass.states.get(chosen) is None:
                        raise ValueError("unknown_entity")
        for key, patch in msg.get("pumps", {}).items():
            if key not in data["pumps"]:
                raise ValueError("invalid_profile")
            change_pump(data["pumps"][key], patch)
        if "setback" in msg:
            change_setback(data, msg["setback"])
        validate(data)
        validate_radiators(hass, data)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        code = str(exc) if isinstance(exc, ValueError) else "invalid_profile"
        connection.send_error(msg["id"], code or "invalid_profile", "")
        return
    if active and not runtime.active:
        if not msg.get("handover") or not (data["rooms"] or data.get("comfort")):
            connection.send_error(msg["id"], "handover_required", "")
            return
        error, detail = handover_error(hass, data)
        if error:
            connection.send_error(msg["id"], error, detail)
            return
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "profile": data, "active": active}
    )
    connection.send_result(msg["id"])


def running(hass):
    entry = loaded(hass)
    if entry is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_loaded"
        )
    return entry


def rule_keys(hass, entities):
    """The running rules of the named thermostats, all of them if none is named."""
    comfort = running(hass).runtime_data.comfort
    own = {
        rule["target"]: key
        for key, rule in comfort.rules.items()
        if not rule.get("reference")
    }
    if entities is None:
        return comfort, list(own.values())
    for entity_id in entities:
        if entity_id not in own:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_rules",
                translation_placeholders={"entity": entity_id},
            )
    return comfort, [own[entity_id] for entity_id in entities]


async def setup(hass):
    """Card, its connection and the services; once for HA, not per installation."""
    websocket_api.async_register_command(hass, subscribe)
    websocket_api.async_register_command(hass, save)

    async def boost(call):
        comfort, keys = rule_keys(hass, call.data["entity_id"])
        for key in keys:
            comfort.boost(key, call.data.get("minutes"))
        await comfort.update()

    async def resume(call):
        comfort, keys = rule_keys(hass, call.data.get("entity_id"))
        for key in keys:
            comfort.resume(key)
        await comfort.update()

    async def set_temperature(call):
        """The setpoint as the card sets it.

        A room with one fixed target keeps the new value. A room that follows
        a plan holds it for a while and then returns to the plan."""
        entry = running(hass)
        runtime = entry.runtime_data
        comfort = runtime.comfort
        entity_id, shown = call.data["entity_id"], call.data["temperature"]
        value = TemperatureConverter.convert(
            shown, hass.config.units.temperature_unit, UnitOfTemperature.CELSIUS
        )
        if not 5 <= value <= 35:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="temperature_range"
            )
        key = next(
            (
                k
                for k, rule in comfort.rules.items()
                if rule["target"] == entity_id and not rule.get("reference")
            ),
            None,
        )
        if key is not None:
            # Whoever sets a temperature has taken over from a running boost.
            comfort.boost_end.pop(key, None)
        if key is not None and any(comfort.rules[key].get(f) for f in PLAN_FIELDS):
            comfort.hold(key, value)
        elif key is not None:
            comfort.override.pop(key, None)
            comfort.chosen.discard(key)
            data = deepcopy(dict(runtime.profile))
            data["comfort"][key]["home"] = round(value, 1)
            hass.config_entries.async_update_entry(
                entry, options={**entry.options, "profile": data}
            )
            # At once, so the pass below already knows the new target.
            runtime.adopt(data, runtime.active)
        if key is None or not runtime.active:
            # Nothing of ours sends it: no rules, or observation only.
            await hass.services.async_call(
                "climate",
                "set_temperature",
                {"entity_id": entity_id, "temperature": shown},
                blocking=True,
                context=call.context,
            )
        await comfort.update()

    hass.services.async_register(
        DOMAIN,
        "set_temperature",
        set_temperature,
        vol.Schema(
            {
                vol.Required("entity_id"): cv.entity_id,
                vol.Required("temperature"): vol.Coerce(float),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "boost",
        boost,
        vol.Schema(
            {
                vol.Required("entity_id"): cv.entity_ids,
                vol.Optional("minutes"): vol.All(
                    vol.Coerce(int), vol.Range(1, BOOST_MAX_MINUTES)
                ),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "resume",
        resume,
        vol.Schema({vol.Optional("entity_id"): cv.entity_ids}),
    )
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_FILE), False)]
    )
    integration = await async_get_integration(hass, DOMAIN)
    # The version in the address makes browsers fetch an updated card.
    frontend.add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
