"""Set up a household from the UI or import a portable JSON profile."""

from copy import deepcopy
from functools import partial
import json
from pathlib import Path
import shutil
from uuid import uuid4

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector as sel
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_conversion import TemperatureConverter
from homeassistant.util.yaml import dump

from . import legacy
from .dashboard import template
from .layout import (
    BOOST_MINUTES,
    DAYS,
    DEVICE_PROGRAM,
    DOMAIN,
    EXTRA_FIELDS,
    MAX_SLOTS,
    DEVICE_DOMAINS,
    SIGNAL_DOMAINS,
    blank,
    input_ids,
    room_valves,
    slot,
    validate,
    valves_for,
)
from .plant import room_store
from .runtime import DATA_DIR, room_thermostats

DAY_NAMES = {
    "de": ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}


def entity(*domains):
    return sel.EntitySelector(sel.EntitySelectorConfig(domain=list(domains)))


def number(low, high, step=1):
    return sel.NumberSelector(
        sel.NumberSelectorConfig(
            min=low, max=high, step=step, mode=sel.NumberSelectorMode.BOX
        )
    )


def choice(options, multi=False):
    return sel.SelectSelector(
        sel.SelectSelectorConfig(
            options=options, multiple=multi, mode=sel.SelectSelectorMode.DROPDOWN
        )
    )


def translated(options, key, multi=False):
    return sel.SelectSelector(
        sel.SelectSelectorConfig(
            options=list(options),
            multiple=multi,
            translation_key=key,
            mode=sel.SelectSelectorMode.DROPDOWN,
        )
    )


def day_text(days, names):
    """Mo–Fr, Sa instead of seven separate names."""
    index = sorted(DAYS.index(d) for d in days)
    runs, start = [], 0
    for i in range(1, len(index) + 1):
        if i == len(index) or index[i] != index[i - 1] + 1:
            run = index[start:i]
            if len(run) >= 3:
                runs.append(f"{names[run[0]]}–{names[run[-1]]}")
            else:
                runs.extend(names[d] for d in run)
            start = i
    return ", ".join(runs)


def slot_text(item, names):
    return (
        f"{day_text(item['days'], names)} · {item['start']}–{item['end']}"
        f" · {item['temperature']:.1f} °C"
    )


def conflict_text(found):
    return ", ".join(f"{valve} ← {' / '.join(c)}" for valve, c in found.items())


def validate_radiators(hass, data):
    registry = er.async_get(hass)
    for rule in data.get("comfort", {}).values():
        if not (settings := rule.get("radiator")):
            continue
        target = registry.async_get(rule["target"])
        if target and target.platform == DOMAIN:
            raise ValueError("radiator_device")
        if settings.get("input"):
            related = [registry.async_get(settings[k]) for k in ("input", "selector")]
            if (
                not target
                or not target.device_id
                or any(
                    not entry or entry.device_id != target.device_id
                    for entry in related
                )
            ):
                raise ValueError("radiator_pair")


def labels(items):
    return [{"value": key, "label": item["name"]} for key, item in items.items()]


def build(fields, defaults, folded=False):
    """Schema from (key, selector, required) rows.

    A row (key, [rows], collapsed) is a section: the dialog shows it folded, so
    rarely changed settings stay out of the way. Defaults are looked up flat."""
    schema = {}
    for key, field, flag in fields:
        if isinstance(field, list):
            schema[vol.Required(key)] = section(
                vol.Schema(build(field, defaults, True)), {"collapsed": bool(flag)}
            )
            continue
        marker = vol.Required if flag else vol.Optional
        if folded and flag and defaults.get(key) not in ("", None):
            # A required value nobody unfolded still arrives with its default.
            schema[marker(key, default=defaults[key])] = field
        elif key in defaults and defaults[key] not in ("", None):
            # suggested_value also allows optional entity selectors to be cleared
            schema[marker(key, description={"suggested_value": defaults[key]})] = field
        else:
            schema[marker(key)] = field
    return schema


def flat(user_input):
    """Values of a dialog without its section grouping."""
    result = {}
    for key, value in user_input.items():
        if isinstance(value, dict):
            result.update(value)
        else:
            result[key] = value
    return result


def form(handler, step, fields, defaults=None, error=None, details=None):
    return handler.async_show_form(
        step_id=step,
        data_schema=vol.Schema(build(fields, defaults or {})),
        errors={"base": error} if error else {},
        description_placeholders={
            "detail": details or "",
            # What keeps a change from being stored under active control.
            "problem": getattr(handler, "problem", ""),
        },
    )


# Room settings that rarely need a change; the dialog folds them away.
ROOM_ADVANCED = {
    "driver": "auto",
    "delay": 180,
    "band": 0.25,
    "max_duty": 0.9,
    "lookahead": True,
    "extend": False,
}
DRIVERS = ("auto", "switch", "homematic")
# Rules by dialog: the leading field switches a rule on, its companions follow.
RULE_GROUPS = {
    "comfort_rules": {
        "windows": ("window_temp", "window_minutes"),
        "boost": ("boost_temp", "boost_minutes"),
        "override_minutes": (),
    },
    "comfort_more": {
        "home_signal": ("away", "delay"),
        "guest": (),
        "device": ("device_temp", "device_start", "device_end"),
        "schedule": ("scheduled",),
        "manual": ("manual_value",),
    },
}
# Menu entries that carry the name of a room, pump or circuit are built here;
# the fixed ones beside them need their text in the same place.
TEXT = {
    "de": {
        "room_add": "+ Raum hinzufügen (Fußbodenheizung)",
        "radiator_add": "+ Heizkörperthermostat hinzufügen",
        "migrate": "Raum von einem alten Thermostat übernehmen",
        "comfort_import": "Profile aus Datei importieren",
        "environment": "Nachtabsenkung & Temperatursensoren",
        "pump_relay": "+ Pumpe hinzufügen (Ein/Aus)",
        "pump_pressure": "+ Pumpe hinzufügen (druckgeregelt)",
        "circuit_add": "+ Heizkreis hinzufügen",
        "pump": "Pumpe",
        "circuit": "Heizkreis",
        "radiator": "Heizkörper",
        "parallel": "gleichzeitig",
    },
    "en": {
        "room_add": "+ Add room (underfloor heating)",
        "radiator_add": "+ Add radiator thermostat",
        "migrate": "Take a room over from an old thermostat",
        "comfort_import": "Import profiles from a file",
        "environment": "Night setback & temperature sensors",
        "pump_relay": "+ Add pump (on/off)",
        "pump_pressure": "+ Add pump (pressure controlled)",
        "circuit_add": "+ Add heating circuit",
        "pump": "Pump",
        "circuit": "Circuit",
        "radiator": "radiator",
        "parallel": "at once",
    },
}


PUMP_BINDINGS = ("kind", "entity", "mode", "control", "circuits") + tuple(
    "measured_" + f for f in ("flow", "head", "power", "rpm")
)


def bindings(profile):
    """What active control reads and switches; the rest are names and numbers."""
    fields = ("sensor", "valve", "more_valves", "source", "driver", "circuit")
    return (
        {k: [r.get(f) for f in fields] for k, r in profile["rooms"].items()},
        {
            k: {f: v for f, v in p.items() if f in PUMP_BINDINGS}
            for k, p in profile["pumps"].items()
        },
        profile.get("outdoor"),
        profile.get("flow"),
    )


def handover_error(hass, profile):
    """Why active control may not run this installation: (error, detail)."""
    missing = sorted(k for k in input_ids(profile) if hass.states.get(k) is None)
    empty_pumps = [
        p["name"] for p in profile["pumps"].values() if not valves_for(profile, p)
    ]
    hm = any(r["driver"] == "homematic" for r in profile["rooms"].values())
    if hm and not hass.services.has_service("homematicip_local", "switch_set_on_time"):
        missing.append("homematicip_local.switch_set_on_time")
    for p in profile["pumps"].values():
        state = hass.states.get(p["entity"])
        if (
            p["kind"] == "pressure"
            and state
            and state.attributes.get("unit_of_measurement") != "m"
        ):
            missing.append(p["entity"] + " (m)")
    if missing or empty_pumps:
        return "bindings_missing", ", ".join(missing + empty_pumps)
    found = legacy.conflicts(hass, profile)
    if found:
        return "actuator_conflict", conflict_text(found)
    return None, ""


class Setup(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 2

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        error = None
        if user_input is not None:
            data = blank()
            try:
                if user_input.get("profile_file"):

                    def read():
                        with process_uploaded_file(
                            self.hass, user_input["profile_file"]
                        ) as path:
                            if path.stat().st_size > 4_000_000:
                                raise ValueError("invalid_profile")
                            return validate(
                                json.loads(path.read_text(encoding="utf-8-sig"))
                            )

                    data = await self.hass.async_add_executor_job(read)
                    validate_radiators(self.hass, data)
                return self.async_create_entry(
                    title=user_input["name"], data={"profile": data}
                )
            except (OSError, ValueError, TypeError, KeyError, OverflowError):
                error = "invalid_profile"
        return form(
            self,
            "user",
            [
                ("name", str, True),
                (
                    "profile_file",
                    sel.FileSelector(sel.FileSelectorConfig(accept=".json")),
                    False,
                ),
            ],
            {"name": "Fußbodenheizung"},
            error,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return Options()


class Options(config_entries.OptionsFlow):
    def __init__(self):
        self.room = None  # room in the dialog
        self.key = None  # its profile, or a pump or circuit
        self.pump_kind = None
        self.slots = []
        self.slot = None
        self.legacy = None

    def __getattr__(self, name):
        # Menu entries for single rooms, profiles, pumps and circuits.
        prefix = "async_step_open_"
        if name.startswith(prefix):
            kind, _, key = name[len(prefix) :].partition("_")
            if kind in ("room", "profile", "pump", "circuit") and key:
                return partial(self.open, kind, key)
        raise AttributeError(name)

    @property
    def profile(self):
        return self.config_entry.options.get(
            "profile", self.config_entry.data["profile"]
        )

    @property
    def active(self):
        return self.config_entry.options.get("active", False)

    def text(self, key):
        language = "de" if self.hass.config.language.startswith("de") else "en"
        return TEXT[language][key]

    def save(self, data, active=None):
        """Store the installation; the operating mode stays unless given.

        Under active control a change of what is read and switched must pass
        the checks of the handover, so a new valve cannot start unchecked."""
        validate(data)
        validate_radiators(self.hass, data)
        if active is None:
            active = self.active
        if not (data["rooms"] or data.get("comfort")):
            active = False  # nothing left to control
        if active and bindings(data) != bindings(self.profile):
            error, self.problem = self.handover_error(data)
            if error:
                raise ValueError(
                    {"actuator_conflict": "active_conflict"}.get(
                        error, "active_bindings"
                    )
                )
        return self.async_create_entry(
            title="", data={"profile": data, "active": active}
        )

    def handover_error(self, profile):
        return handover_error(self.hass, profile)

    def thermostats(self):
        return room_thermostats(self.hass, self.config_entry, self.profile)

    def room_target(self, key):
        """The thermostat that carries the setpoint of a room."""
        return next((t for t, room in self.thermostats().items() if room == key), None)

    def bound(self):
        """Profile key by the room whose thermostat the profile sets."""
        rooms = self.thermostats()
        return {
            rooms[rule["target"]]: key
            for key, rule in self.profile.get("comfort", {}).items()
            if rule["target"] in rooms
        }

    def rule(self):
        """The profile in the dialog. A room without one starts from its thermostat."""
        if self.key:
            return self.profile["comfort"][self.key]
        if self.room is None:
            return {}
        target = self.room_target(self.room)
        state = self.hass.states.get(target) if target else None
        home = state.attributes.get("temperature") if state else None
        if isinstance(home, (int, float)):
            home = TemperatureConverter.convert(
                home, self.hass.config.units.temperature_unit, "°C"
            )
        if not isinstance(home, (int, float)) or not 5 <= home <= 35:
            home = 21
        return {
            "name": self.profile["rooms"][self.room]["name"],
            "target": target,
            "home": round(home, 1),
        }

    def store_rule(self, data, rule):
        data.setdefault("comfort", {})[self.key or uuid4().hex] = rule

    async def async_step_init(self, user_input=None):
        return self.async_show_menu(
            step_id="init",
            menu_options=["rooms", "heating", "operation", "dashboard"],
        )

    async def async_step_dashboard(self, user_input=None):
        """A dashboard view with the card, to paste into a raw configuration."""
        if user_input is not None:
            # Nothing to save: the options stay as they are.
            return self.async_create_entry(
                title="", data=dict(self.config_entry.options)
            )
        config = template(self.hass.config.language)
        text = sel.TextSelector(sel.TextSelectorConfig(multiline=True))
        return form(self, "dashboard", [("yaml", text, False)], {"yaml": dump(config)})

    async def async_step_rooms(self, user_input=None):
        """Every room and radiator, and the ways to add one."""
        self.room = self.key = None
        profile, bound = self.profile, self.bound()
        circuits, comfort = profile["circuits"], profile.get("comfort", {})

        def by_name(pair):
            return pair[1]["name"].casefold()

        options = {}
        for key, room in sorted(profile["rooms"].items(), key=by_name):
            label = room["name"]
            if len(circuits) > 1:
                label += " · " + circuits[room["circuit"]]["name"]
            if key in bound:
                label += f" · {comfort[bound[key]]['home']:.1f} °C"
            options["open_room_" + key] = label
        for key, rule in sorted(comfort.items(), key=by_name):
            if key not in bound.values():
                options["open_profile_" + key] = (
                    f"{rule['name']} · {self.text('radiator')} · {rule['home']:.1f} °C"
                )
        steps = ["room_add", "radiator_add"]
        if legacy.candidates(self.hass):
            steps.append("migrate")
        steps.append("comfort_import")
        options.update({step: self.text(step) for step in steps})
        return self.async_show_menu(step_id="rooms", menu_options=options)

    async def open(self, kind, key, user_input=None):
        group = {"pump": "pumps", "circuit": "circuits", "profile": "comfort"}.get(
            kind, "rooms"
        )
        if key not in self.profile.get(group, {}):
            return await self.async_step_init()
        if kind == "room":
            self.room, self.key = key, self.bound().get(key)
            return await self.async_step_room_menu()
        if kind == "profile":
            self.room, self.key = None, key
            return await self.async_step_room_menu()
        self.key, self.pump_kind = key, None
        if kind == "pump":
            return await self.async_step_pump()
        return await self.async_step_circuit()

    async def async_step_room_menu(self, user_input=None):
        """Everything about one room or radiator in one place."""
        rule = self.rule()
        options = ["comfort"]
        if not rule.get("reference"):
            options += ["comfort_slots_open", "comfort_rules", "comfort_more"]
        if self.room is None:
            row = er.async_get(self.hass).async_get(rule["target"])
            if rule.get("reference") != rule["target"] and not (
                row and row.platform == DOMAIN
            ):
                options.append("comfort_radiator")
            options.append("comfort_confirm")
        else:
            if self.key:
                options.append("comfort_reset")
            options = ["room", *options, "room_remove"]
        return self.async_show_menu(
            step_id="room_menu",
            menu_options=options,
            # HA fills no placeholders into the title of a menu.
            description_placeholders={
                "detail": f"{rule['name']} · {rule['target']} · {rule['home']:.1f} °C"
            },
        )

    async def async_step_heating(self, user_input=None):
        """Night setback, sensors, pumps and circuits."""
        profile = self.profile
        options = {"environment": self.text("environment")}
        for key, pump in profile["pumps"].items():
            options["open_pump_" + key] = f"{self.text('pump')}: {pump['name']}"
        if profile["circuits"]:
            options["pump_relay"] = self.text("pump_relay")
            options["pump_pressure"] = self.text("pump_pressure")
        for key, item in profile["circuits"].items():
            options["open_circuit_" + key] = (
                f"{self.text('circuit')}: {item['name']}"
                f" · {item['limit']} {self.text('parallel')}"
            )
        options["circuit_add"] = self.text("circuit_add")
        return self.async_show_menu(step_id="heating", menu_options=options)

    async def async_step_comfort_import(self, user_input=None):
        error = None
        if user_input is not None:
            try:

                def read():
                    with process_uploaded_file(self.hass, user_input["file"]) as path:
                        if path.stat().st_size > 1_000_000:
                            raise ValueError("invalid_profile")
                        return json.loads(path.read_text(encoding="utf-8-sig"))

                additions = await self.hass.async_add_executor_job(read)
                data = deepcopy(dict(self.profile))
                if not isinstance(additions, dict) or not additions:
                    raise ValueError("invalid_profile")
                profiles = data.setdefault("comfort", {})
                for key, rule in additions.items():
                    if key in profiles and profiles[key] != rule:
                        raise ValueError("duplicate_entity")
                    profiles[key] = rule
                validate(data)
                for rule in additions.values():
                    state = self.hass.states.get(rule["target"])
                    if not state or "heat" not in state.attributes.get(
                        "hvac_modes", []
                    ):
                        raise ValueError("heat_target")
                return self.save(data)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                error = (
                    str(exc)
                    if str(exc)
                    in (
                        "heat_target",
                        "duplicate_entity",
                        "radiator_device",
                        "radiator_pair",
                    )
                    else "invalid_profile"
                )
        return form(
            self,
            "comfort_import",
            [("file", sel.FileSelector(sel.FileSelectorConfig(accept=".json")), True)],
            error=error,
        )

    async def async_step_radiator_add(self, user_input=None):
        self.room = self.key = None
        return await self.async_step_comfort()

    async def async_step_comfort_reset(self, user_input=None):
        return await self.async_step_comfort_confirm()

    async def rules(self, step, sections, user_input):
        """One dialog of rules; the rules of the other dialog stay as they are."""
        item = self.rule()
        groups = RULE_GROUPS[step]
        error = None
        if user_input is not None:
            user_input = flat(user_input)
            data = deepcopy(dict(self.profile))
            owned = EXTRA_FIELDS.intersection(
                groups, *(companions for companions in groups.values())
            )
            rule = {k: v for k, v in item.items() if k not in owned}
            for field, companions in groups.items():
                if user_input.get(field):
                    rule[field] = user_input[field]
                    rule.update(
                        {
                            k: user_input[k]
                            for k in companions
                            if k in user_input and user_input[k] != ""
                        }
                    )
            if "boost" in groups:
                # A boost can be started by hand; its values need no trigger.
                rule.update(
                    {
                        k: int(user_input[k]) if k == "boost_minutes" else user_input[k]
                        for k in groups["boost"]
                        if user_input.get(k) not in (None, "")
                    }
                )
            if "override_minutes" in rule:
                rule["override_minutes"] = int(rule["override_minutes"])
            self.store_rule(data, rule)
            try:
                return self.save(data)
            except ValueError as exc:
                error = str(exc)
        current = user_input if user_input is not None else item
        # Open what is in use, fold the rest.
        fields = [(key, rows, not current.get(lead)) for key, lead, rows in sections]
        defaults = {
            "away": 19,
            "delay": 30,
            "scheduled": 23,
            "device_temp": 23,
            # What a boost started by hand uses while nothing is entered.
            "boost_temp": min(35.0, item.get("home", 21) + 2),
            "boost_minutes": BOOST_MINUTES,
            "window_temp": 12,
            "window_minutes": 1,
            "override_minutes": 0,
            **item,
        }
        return form(
            self,
            step,
            fields,
            user_input if user_input is not None else defaults,
            error,
            item["name"],
        )

    async def async_step_comfort_rules(self, user_input=None):
        signal = entity(*SIGNAL_DOMAINS)
        windows = sel.EntitySelector(
            sel.EntitySelectorConfig(domain="binary_sensor", multiple=True)
        )
        sections = [
            (
                "windows",
                "windows",
                [
                    ("windows", windows, False),
                    ("window_temp", number(5, 35, 0.1), False),
                    ("window_minutes", number(0, 30), False),
                ],
            ),
            (
                "boost",
                "boost",
                [
                    ("boost", signal, False),
                    ("boost_temp", number(5, 35, 0.1), False),
                    ("boost_minutes", number(1, 240), False),
                ],
            ),
            (
                "override",
                "override_minutes",
                [("override_minutes", number(0, 1440), False)],
            ),
        ]
        return await self.rules("comfort_rules", sections, user_input)

    async def async_step_comfort_more(self, user_input=None):
        signal = entity(*SIGNAL_DOMAINS)
        sections = [
            (
                "presence",
                "home_signal",
                [
                    ("home_signal", signal, False),
                    ("away", number(5, 35, 0.1), False),
                    ("delay", number(0, 1440), False),
                    ("guest", signal, False),
                ],
            ),
            (
                "device",
                "device",
                [
                    ("device", entity(*DEVICE_DOMAINS), False),
                    ("device_temp", number(5, 35, 0.1), False),
                    ("device_start", str, False),
                    ("device_end", str, False),
                ],
            ),
            (
                "schedule",
                "schedule",
                [
                    ("schedule", entity("schedule"), False),
                    ("scheduled", number(5, 35, 0.1), False),
                ],
            ),
            (
                "manual",
                "manual",
                [
                    ("manual", signal, False),
                    ("manual_value", entity("input_number", "number"), False),
                ],
            ),
        ]
        return await self.rules("comfort_more", sections, user_input)

    async def async_step_comfort_radiator(self, user_input=None):
        item = self.profile["comfort"][self.key]
        defaults = {
            "band": 0.25,
            "limit": 3,
            "timeout": 180,
            **item.get("radiator", {}),
        }
        error = None
        if user_input is not None:
            user_input = flat(user_input)
            data = deepcopy(dict(self.profile))
            rule = data["comfort"][self.key]
            if user_input.get("sensor"):
                rule["radiator"] = {
                    **{k: defaults[k] for k in ("band", "limit", "timeout")},
                    **user_input,
                }
            else:
                rule.pop("radiator", None)
            try:
                return self.save(data)
            except ValueError as exc:
                error = str(exc)
        fields = [
            ("sensor", entity("sensor"), False),
            (
                "aqara",
                [
                    ("input", entity("number"), False),
                    ("selector", entity("select"), False),
                ],
                not (user_input or defaults).get("input"),
            ),
            (
                "advanced",
                [
                    ("band", number(0.1, 1, 0.05), False),
                    ("limit", number(0.5, 5, 0.5), False),
                    ("timeout", number(10, 360), False),
                ],
                True,
            ),
        ]
        return form(
            self,
            "comfort_radiator",
            fields,
            user_input or defaults,
            error,
            item["name"],
        )

    async def async_step_comfort_slots_open(self, user_input=None):
        self.slots = deepcopy(self.rule().get("slots", []))
        return await self.async_step_comfort_slots()

    @property
    def day_names(self):
        return DAY_NAMES["de" if self.hass.config.language.startswith("de") else "en"]

    async def async_step_comfort_slots(self, user_input=None):
        options = []
        if len(self.slots) < MAX_SLOTS:
            options.append("comfort_slot_add")
        if self.slots:
            options.append("comfort_slot_pick")
        options.append("comfort_slots_save")
        listing = "\n".join(
            f"{i}. {slot_text(item, self.day_names)}"
            for i, item in enumerate(self.slots, 1)
        )
        return self.async_show_menu(
            step_id="comfort_slots",
            menu_options=options,
            description_placeholders={
                "name": self.rule()["name"],
                "detail": listing or "–",
            },
        )

    async def async_step_comfort_slot_add(self, user_input=None):
        self.slot = None
        return await self.async_step_comfort_slot()

    async def async_step_comfort_slot_pick(self, user_input=None):
        if user_input is not None:
            self.slot = int(user_input["item"])
            return await self.async_step_comfort_slot()
        options = [
            {"value": str(i), "label": slot_text(item, self.day_names)}
            for i, item in enumerate(self.slots)
        ]
        return form(self, "comfort_slot_pick", [("item", choice(options), True)])

    async def async_step_comfort_slot(self, user_input=None):
        error = None
        if user_input is not None:
            if user_input.get("remove") and self.slot is not None:
                del self.slots[self.slot]
                return await self.async_step_comfort_slots()
            item = {
                "days": [d for d in DAYS if d in user_input.get("days", [])],
                "start": str(user_input.get("start", ""))[:5],
                "end": str(user_input.get("end", ""))[:5],
                "temperature": float(user_input["temperature"]),
            }
            try:
                slot(item)
            except ValueError as exc:
                error = str(exc)
            else:
                if self.slot is None:
                    self.slots.append(item)
                else:
                    self.slots[self.slot] = item
                return await self.async_step_comfort_slots()
        current = self.slots[self.slot] if self.slot is not None else {}
        defaults = {
            "days": ["mon", "tue", "wed", "thu", "fri"],
            "start": "06:00:00",
            "end": "08:00:00",
            "temperature": 22,
        }
        if current:
            defaults = {
                "days": current["days"],
                "start": current["start"] + ":00",
                "end": current["end"] + ":00",
                "temperature": current["temperature"],
            }
        fields = [
            ("days", translated(DAYS, "weekday", True), True),
            ("start", sel.TimeSelector(), True),
            ("end", sel.TimeSelector(), True),
            ("temperature", number(5, 35, 0.1), True),
        ]
        if self.slot is not None:
            fields.append(("remove", bool, False))
        return form(
            self,
            "comfort_slot",
            fields,
            user_input or defaults,
            error,
            self.rule()["name"],
        )

    async def async_step_comfort_slots_save(self, user_input=None):
        data = deepcopy(dict(self.profile))
        rule = deepcopy(dict(self.rule()))
        if self.slots:
            rule["slots"] = self.slots
        else:
            rule.pop("slots", None)
        self.store_rule(data, rule)
        try:
            return self.save(data)
        except ValueError as exc:
            reason = str(exc)
            return self.async_abort(
                reason=reason
                if reason in ("slots_or_schedule", "conflicting_profile")
                else "invalid_profile"
            )

    async def async_step_comfort_confirm(self, user_input=None):
        if user_input and user_input.get("confirm"):
            data = deepcopy(dict(self.profile))
            del data["comfort"][self.key]
            return self.save(data)
        return form(
            self,
            "comfort_confirm",
            [("confirm", bool, True)],
            details=self.profile["comfort"][self.key]["name"],
        )

    async def async_step_comfort(self, user_input=None):
        item = self.rule()
        defaults = {
            "home": 21,
            "away": 19,
            "delay": 30,
            "device_program": "warn",
            **item,
        }
        error = None
        if user_input is not None:
            user_input = flat(user_input)
            data = deepcopy(dict(self.profile))
            rule = {
                **{
                    k: item[k]
                    for k in EXTRA_FIELDS | {"away", "delay", "radiator", "slots"}
                    if k in item
                },
                **user_input,
            }
            if self.room is not None:
                # A room keeps its own name and thermostat.
                rule.update(name=item["name"], target=item["target"])
            if not rule.get("people") and not rule.get("home_signal"):
                rule.pop("away", None)
                rule.pop("delay", None)
            state = self.hass.states.get(rule["target"] or "")
            if state is None or "heat" not in state.attributes.get("hvac_modes", []):
                error = "heat_target"
            else:
                self.store_rule(data, rule)
                try:
                    return self.save(data)
                except ValueError as exc:
                    error = str(exc)
        fields = []
        if self.room is None:
            fields += [("name", str, True), ("target", entity("climate"), True)]
        fields += [
            ("home", number(5, 35, 0.1), True),
            (
                "people",
                sel.EntitySelector(
                    sel.EntitySelectorConfig(domain="person", multiple=True)
                ),
                False,
            ),
            ("away", number(5, 35, 0.1), False),
            ("delay", number(0, 1440), False),
            (
                "advanced",
                [
                    ("reference", entity("climate"), False),
                    (
                        "device_program",
                        translated(DEVICE_PROGRAM, "device_program"),
                        False,
                    ),
                ],
                not (user_input or defaults).get("reference"),
            ),
        ]
        return form(
            self, "comfort", fields, user_input or defaults, error, item.get("name")
        )

    async def async_step_operation(self, user_input=None):
        error = detail = None
        if user_input is not None:
            active = user_input["active"]
            if not active:
                return self.save(self.profile, False)
            if not user_input.get("handover") or not (
                self.profile["rooms"] or self.profile.get("comfort")
            ):
                error = "handover_required"
            else:
                error, detail = self.handover_error(self.profile)
                if not error:
                    return self.save(self.profile, True)
        return form(
            self,
            "operation",
            [("active", bool, True), ("handover", bool, False)],
            {"active": self.active},
            error,
            detail,
        )

    async def async_step_environment(self, user_input=None):
        """Shared sensors and the night setback of the heat source."""
        error = None
        if user_input is not None:
            user_input = flat(user_input)
            data = deepcopy(dict(self.profile))
            for field in ("outdoor", "flow", "setback"):
                data.pop(field, None)
            for field in ("outdoor", "flow"):
                if user_input.get(field):
                    data[field] = user_input[field]
            if user_input.get("setback_delta"):
                data["setback"] = {
                    "start": str(user_input.get("setback_start", ""))[:5],
                    "end": str(user_input.get("setback_end", ""))[:5],
                    "delta": float(user_input["setback_delta"]),
                }
            try:
                return self.save(data)
            except ValueError as exc:
                error = str(exc)
        night = self.profile.get("setback", {})
        defaults = {
            "outdoor": self.profile.get("outdoor"),
            "flow": self.profile.get("flow"),
            "setback_start": night.get("start", "21:00") + ":00",
            "setback_end": night.get("end", "05:00") + ":00",
            "setback_delta": night.get("delta", 0),
        }
        fields = [
            (
                "setback",
                [
                    ("setback_delta", number(0, 10, 0.1), True),
                    ("setback_start", sel.TimeSelector(), True),
                    ("setback_end", sel.TimeSelector(), True),
                ],
                False,
            ),
            (
                "sensors",
                [(k, entity("sensor"), False) for k in ("outdoor", "flow")],
                False,
            ),
        ]
        return form(
            self,
            "environment",
            fields,
            user_input if user_input is not None else defaults,
            error,
        )

    def item(self, group):
        return self.profile[group].get(self.key, {})

    def commit(self, group, values):
        key = self.key or (
            str(max(map(int, self.profile[group]), default=0) + 1)
            if group == "circuits"
            else uuid4().hex
        )
        data = deepcopy(dict(self.profile))
        data[group][key] = values
        return self.save(data)

    def discard(self, group):
        data = deepcopy(dict(self.profile))
        del data[group][self.key]
        try:
            validate(data)
        except ValueError:
            raise ValueError("in_use") from None
        return self.save(data)

    async def async_step_circuit_add(self, user_input=None):
        self.key = None
        return await self.async_step_circuit()

    async def async_step_circuit(self, user_input=None):
        item = self.item("circuits")
        error = None
        if user_input is not None:
            try:
                if user_input.pop("remove", False):
                    return self.discard("circuits")
                return self.commit(
                    "circuits", dict(user_input, limit=int(user_input["limit"]))
                )
            except ValueError as exc:
                error = str(exc)
        fields = [("name", str, True), ("limit", number(1, 10000), True)]
        if item:
            fields.append(("remove", bool, False))
        return form(self, "circuit", fields, user_input or {"limit": 1, **item}, error)

    def room_fields(self, takeover=False):
        circuits = self.profile["circuits"]
        fields = [("name", str, True)]
        if len(circuits) > 1:
            fields.append(("circuit", choice(labels(circuits)), True))
        fields += [
            ("sensor", entity("sensor"), True),
            ("valve", entity("switch"), True),
            # Further loops of the same room; they open together with the first.
            (
                "more_valves",
                sel.EntitySelector(
                    sel.EntitySelectorConfig(domain="switch", multiple=True)
                ),
                False,
            ),
        ]
        if takeover or self.room is None:
            fields.append(("setpoint", number(5, 35, 0.1), False))
        if not circuits:
            # The first room brings its manifold along.
            fields.append(("limit", number(1, 100), True))
        advanced = [
            ("driver", translated(DRIVERS, "driver"), True),
            ("delay", number(30, 600), True),
            ("band", number(0.05, 2, 0.05), True),
            ("max_duty", number(0.5, 1, 0.05), True),
            ("lookahead", bool, True),
            ("extend", bool, True),
        ]
        source = None
        if not takeover:
            advanced.insert(0, ("source", entity("climate"), False))
            source = self.profile["rooms"].get(self.room, {}).get("source")
        # An existing source stays in view, so it is not dropped unseen.
        return [*fields, ("advanced", advanced, not source)]

    def room_values(self, user_input, item):
        """Dialog values with the folded settings filled in."""
        values = {
            **ROOM_ADVANCED,
            **{k: item[k] for k in ROOM_ADVANCED if k in item},
            **flat(user_input),
        }
        values["delay"] = int(values["delay"])
        if not values.get("more_valves"):
            values.pop("more_valves", None)
        if values["driver"] == "auto":
            # Homematic IP Local switches carry a hardware timer. One driver
            # serves all valves of the room, so every one of them has to.
            registry = er.async_get(self.hass)
            rows = [
                registry.async_get(valve or "")
                for valve in (values.get("valve"), *values.get("more_valves", ()))
            ]
            values["driver"] = (
                "homematic"
                if all(row and row.platform == "homematicip_local" for row in rows)
                else "switch"
            )
        for field in ("source", "setpoint"):
            if values.get(field) in ("", None):
                values.pop(field, None)
        if values.get("source"):
            values.pop("setpoint", None)
        return values

    def store_room(self, values):
        data = deepcopy(dict(self.profile))
        limit = values.pop("limit", 1)
        if not data["circuits"]:
            data["circuits"]["1"] = {
                "name": self.text("circuit") + " 1",
                "limit": int(limit),
            }
        if len(data["circuits"]) == 1:
            values["circuit"] = next(iter(data["circuits"]))
        key = self.room or uuid4().hex
        old = data["rooms"].get(key, {})
        if "model" in old and all(
            old.get(f) == values.get(f)
            for f in ("sensor", "valve", "more_valves", "source")
        ):
            values["model"] = old["model"]
        if "setpoint" in old and "setpoint" not in values and not values.get("source"):
            values["setpoint"] = old["setpoint"]
        data["rooms"][key] = values
        if values.get("source"):
            reg = er.async_get(self.hass).async_get(values["source"])
            if reg and reg.platform == DOMAIN:
                raise ValueError("recursive_source")
        if self.key and self.key in data.get("comfort", {}):
            data["comfort"][self.key]["name"] = values["name"]
        return self.save(data)

    async def async_step_room_add(self, user_input=None):
        self.room = self.key = None
        return await self.async_step_room()

    async def async_step_room(self, user_input=None):
        item = self.profile["rooms"].get(self.room, {})
        error = None
        if user_input is not None:
            user_input = flat(user_input)
            try:
                return self.store_room(self.room_values(user_input, item))
            except ValueError as exc:
                error = str(exc)
        defaults = {"setpoint": 21, "limit": 1, **ROOM_ADVANCED, **item}
        return form(self, "room", self.room_fields(), user_input or defaults, error)

    async def async_step_room_remove(self, user_input=None):
        error = None
        if user_input and user_input.get("confirm"):
            data = deepcopy(dict(self.profile))
            del data["rooms"][self.room]
            if self.key:
                del data["comfort"][self.key]
            try:
                return self.save(data)
            except ValueError as exc:
                error = str(exc)
        return form(
            self,
            "room_remove",
            [("confirm", bool, True)],
            error=error,
            details=self.profile["rooms"][self.room]["name"],
        )

    async def async_step_migrate(self, user_input=None):
        """Take a room over from an earlier thermostat; its YAML stays untouched."""
        found = legacy.candidates(self.hass)
        if not found:
            return self.async_abort(reason="no_legacy")
        if user_input is not None:
            self.legacy = user_input["item"]
            return await self.async_step_migrate_room()
        options = []
        for climate, (switch, _sensor) in sorted(found.items()):
            state = self.hass.states.get(climate)
            name = state.attributes.get("friendly_name", climate) if state else climate
            options.append(
                {"value": climate, "label": f"{name} · {climate} → {switch}"}
            )
        return form(self, "migrate", [("item", choice(options), True)])

    def legacy_defaults(self):
        switch, sensor = legacy.candidates(self.hass)[self.legacy]
        self.room, room = next(
            (
                (k, r)
                for k, r in self.profile["rooms"].items()
                if switch in room_valves(r)
            ),
            (None, {}),
        )
        self.key = self.bound().get(self.room)
        state = self.hass.states.get(self.legacy)
        registry = er.async_get(self.hass).async_get(switch)
        defaults = {
            **ROOM_ADVANCED,
            "limit": 1,
            "name": state.attributes.get("friendly_name", self.legacy),
            "circuit": next(iter(self.profile["circuits"]), None),
            "driver": "homematic"
            if registry and registry.platform == "homematicip_local"
            else "switch",
            **{k: v for k, v in room.items() if k not in ("source", "model")},
            # A further valve of a room stays where it is.
            "valve": room["valve"] if room else switch,
        }
        if sensor:
            defaults["sensor"] = sensor
        target = state.attributes.get("temperature")
        if isinstance(target, (int, float)):
            target = TemperatureConverter.convert(
                target, self.hass.config.units.temperature_unit, "°C"
            )
            if 5 <= target <= 35:
                defaults["setpoint"] = round(target, 1)
        return room, defaults

    async def async_step_migrate_room(self, user_input=None):
        room, defaults = self.legacy_defaults()
        error = None
        if user_input is not None:
            user_input = flat(user_input)
            values = self.room_values(user_input, room)
            try:
                result = self.store_room(values)
            except ValueError as exc:
                error = str(exc)
            else:
                # Validated: carry the learned model over and set an existing
                # thermostat before the options reload the installation.
                if room and all(
                    room.get(f) == values.get(f)
                    for f in ("sensor", "valve", "more_valves")
                ):
                    await self.hass.async_add_executor_job(
                        self.keep_history, room, values
                    )
                if room and not room.get("source") and "setpoint" in values:
                    unique_id = f"{self.config_entry.entry_id}_room_{self.room}_climate"
                    own = er.async_get(self.hass).async_get_entity_id(
                        "climate", DOMAIN, unique_id
                    )
                    if own:
                        await self.hass.services.async_call(
                            "climate",
                            "set_temperature",
                            {"entity_id": own, "temperature": values["setpoint"]},
                            blocking=True,
                        )
                return result
        return form(
            self,
            "migrate_room",
            self.room_fields(takeover=True),
            user_input or defaults,
            error,
            self.legacy,
        )

    def keep_history(self, old, new):
        """Same sensor and valve: carry the learned model over to the new binding."""
        root = self.hass.config.path(DATA_DIR, self.config_entry.entry_id)
        source = room_store(Path(root), self.room, old)
        target = room_store(Path(root), self.room, new)
        if source.is_dir() and not target.exists():
            shutil.copytree(source, target)

    async def async_step_pump_relay(self, user_input=None):
        self.key, self.pump_kind = None, "relay"
        return await self.async_step_pump()

    async def async_step_pump_pressure(self, user_input=None):
        self.key, self.pump_kind = None, "pressure"
        return await self.async_step_pump()

    async def async_step_pump(self, user_input=None):
        item = self.item("pumps")
        kind = self.pump_kind or item["kind"]
        circuits = self.profile["circuits"]
        error = None
        defaults = dict(
            circuits=list(circuits),
            delay=180,
            mode_value="Normal",
            control_value="Konstantdruck",
            head_min=2.0,
            head_max=5.0,
            night_head_max=2.5,
            head_per_valve=0.3,
            deadband=0.3,
            night_start="21:30",
            night_end="05:00",
        )
        if user_input is not None:
            user_input = flat(user_input)
            values = dict(
                user_input,
                kind=kind,
                delay=int(
                    user_input.get("delay", item.get("delay", defaults["delay"]))
                ),
            )
            # One circuit needs no choice.
            values.setdefault("circuits", list(circuits))
            if kind == "pressure":
                # The folded night limit stays inside the head limits.
                values["night_head_max"] = min(
                    max(values["night_head_max"], values["head_min"]),
                    max(values["head_max"], values["head_min"]),
                )
            try:
                if values.pop("remove", False):
                    return self.discard("pumps")
                return self.commit("pumps", values)
            except ValueError as exc:
                error = str(exc)
        fields = [("name", str, True)]
        if len(circuits) > 1:
            fields.append(("circuits", choice(labels(circuits), True), True))
        fields.append(
            ("entity", entity("switch" if kind == "relay" else "number"), True)
        )
        if kind == "pressure":
            fields += [
                ("mode", entity("sensor", "select"), True),
                ("mode_value", str, True),
                ("control", entity("sensor", "select"), True),
                ("control_value", str, True),
                (
                    "head",
                    [
                        ("head_min", number(0.1, 50, 0.1), True),
                        ("head_max", number(0.1, 50, 0.1), True),
                        ("head_per_valve", number(0, 5, 0.1), True),
                    ],
                    False,
                ),
                (
                    "night",
                    [
                        ("night_start", str, True),
                        ("night_end", str, True),
                        ("night_head_max", number(0.1, 50, 0.1), True),
                    ],
                    True,
                ),
                (
                    "measured",
                    [
                        ("measured_" + k, entity("sensor"), False)
                        for k in ("head", "flow", "power", "rpm")
                    ],
                    not any(k.startswith("measured_") for k in item),
                ),
            ]
        advanced = [("delay", number(0, 900), True)]
        if kind == "pressure":
            advanced.append(("deadband", number(0.1, 2, 0.05), True))
        fields.append(("advanced", advanced, True))
        if item:
            fields.append(("remove", bool, False))
        return form(self, "pump", fields, user_input or {**defaults, **item}, error)
