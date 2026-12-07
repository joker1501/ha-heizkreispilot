"""Set up a household from the UI or import a portable JSON profile."""

from copy import deepcopy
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

from . import legacy
from .layout import (
    DAYS,
    DEVICE_PROGRAM,
    DOMAIN,
    EXTRA_FIELDS,
    MAX_SLOTS,
    SIGNAL_DOMAINS,
    blank,
    input_ids,
    slot,
    validate,
    valves_for,
)
from .plant import room_store
from .runtime import DATA_DIR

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
        description_placeholders={"detail": details or ""},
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


class Setup(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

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
        self.group = None
        self.key = None
        self.pump_kind = None
        self.slots = []
        self.slot = None
        self.legacy = None

    @property
    def profile(self):
        return self.config_entry.options.get(
            "profile", self.config_entry.data["profile"]
        )

    @property
    def active(self):
        return self.config_entry.options.get("active", False)

    def save(self, data, active=False):
        validate(data)
        validate_radiators(self.hass, data)
        return self.async_create_entry(
            title="", data={"profile": data, "active": active}
        )

    async def async_step_init(self, user_input=None):
        options = ["comfort_menu", "environment", "operation"]
        if not self.active:
            options.insert(0, "plant_menu")
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_plant_menu(self, user_input=None):
        options = ["circuit"]
        if self.profile["circuits"]:
            options = ["room", "circuit", "pump_type", "migrate", "edit", "remove"]
        return self.async_show_menu(step_id="plant_menu", menu_options=options)

    async def async_step_comfort_menu(self, user_input=None):
        options = ["comfort_add"]
        if self.profile.get("comfort"):
            options.insert(0, "comfort_pick")
        if not self.active:
            options.append("comfort_import")
        return self.async_show_menu(step_id="comfort_menu", menu_options=options)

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
                return self.save(data, self.active)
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

    async def async_step_comfort_add(self, user_input=None):
        self.key = None
        return await self.async_step_comfort()

    def comfort_picker(self, step):
        rules = sorted(
            self.profile["comfort"].items(), key=lambda pair: pair[1]["name"].casefold()
        )
        options = [
            {"value": key, "label": rule["name"] + " · " + rule["target"]}
            for key, rule in rules
        ]
        return form(self, step, [("item", choice(options), True)])

    async def async_step_comfort_pick(self, user_input=None):
        profiles = self.profile["comfort"]
        if user_input is None and len(profiles) > 1:
            return self.comfort_picker("comfort_pick")
        self.key = user_input["item"] if user_input else next(iter(profiles))
        return await self.async_step_comfort_profile()

    async def async_step_comfort_profile(self, user_input=None):
        """Everything about one profile in one place."""
        rule = self.profile["comfort"][self.key]
        options = ["comfort"]
        if not rule.get("reference"):
            options += ["comfort_slots_open", "comfort_rules"]
        row = er.async_get(self.hass).async_get(rule["target"])
        if rule.get("reference") != rule["target"] and not (
            row and row.platform == DOMAIN
        ):
            options.append("comfort_radiator")
        options.append("comfort_confirm")
        return self.async_show_menu(
            step_id="comfort_profile",
            menu_options=options,
            description_placeholders={
                "name": rule["name"],
                "detail": f"{rule['target']} · {rule['home']:.1f} °C",
            },
        )

    async def async_step_comfort_rules(self, user_input=None):
        item = self.profile["comfort"][self.key]
        error = None
        if user_input is not None:
            user_input = flat(user_input)
            data = deepcopy(dict(self.profile))
            rule = {k: v for k, v in item.items() if k not in EXTRA_FIELDS}
            groups = {
                "home_signal": ("away", "delay"),
                "guest": (),
                "schedule": ("scheduled",),
                "manual": ("manual_value",),
                "device": ("device_temp", "device_start", "device_end"),
                "boost": ("boost_temp", "boost_minutes"),
                "windows": ("window_temp", "window_minutes"),
            }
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
            if user_input.get("override_minutes"):
                rule["override_minutes"] = int(user_input["override_minutes"])
            data["comfort"][self.key] = rule
            try:
                return self.save(data, self.active)
            except ValueError as exc:
                error = str(exc)
        signal = entity(*SIGNAL_DOMAINS)
        current = user_input if user_input is not None else item

        def group(key, lead, rows):
            # Open what is in use, fold the rest.
            return (key, rows, not current.get(lead))

        fields = [
            group(
                "presence",
                "home_signal",
                [
                    ("home_signal", signal, False),
                    ("away", number(5, 35, 0.1), False),
                    ("delay", number(0, 1440), False),
                    ("guest", signal, False),
                ],
            ),
            group(
                "windows",
                "windows",
                [
                    (
                        "windows",
                        sel.EntitySelector(
                            sel.EntitySelectorConfig(
                                domain="binary_sensor", multiple=True
                            )
                        ),
                        False,
                    ),
                    ("window_temp", number(5, 35, 0.1), False),
                    ("window_minutes", number(0, 30), False),
                ],
            ),
            group(
                "boost",
                "boost",
                [
                    ("boost", signal, False),
                    ("boost_temp", number(5, 35, 0.1), False),
                    ("boost_minutes", number(1, 240), False),
                ],
            ),
            group(
                "device",
                "device",
                [
                    ("device", signal, False),
                    ("device_temp", number(5, 35, 0.1), False),
                    ("device_start", str, False),
                    ("device_end", str, False),
                ],
            ),
            group(
                "schedule",
                "schedule",
                [
                    ("schedule", entity("schedule"), False),
                    ("scheduled", number(5, 35, 0.1), False),
                ],
            ),
            group(
                "manual",
                "manual",
                [
                    ("manual", signal, False),
                    ("manual_value", entity("input_number", "number"), False),
                ],
            ),
            group(
                "override",
                "override_minutes",
                [("override_minutes", number(0, 1440), False)],
            ),
        ]
        return form(
            self,
            "comfort_rules",
            fields,
            user_input
            if user_input is not None
            else {
                "away": 19,
                "delay": 30,
                "scheduled": 23,
                "device_temp": 23,
                "boost_temp": 25,
                "boost_minutes": 30,
                "window_temp": 12,
                "window_minutes": 1,
                "override_minutes": 0,
                **item,
            },
            error,
            item["name"],
        )

    async def async_step_comfort_radiator(self, user_input=None):
        item = self.profile["comfort"][self.key]
        defaults = {"band": 0.25, "limit": 3, "timeout": 60, **item.get("radiator", {})}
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
                return self.save(data, self.active)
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
                    ("timeout", number(10, 180), False),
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
        self.slots = deepcopy(self.profile["comfort"][self.key].get("slots", []))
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
                "name": self.profile["comfort"][self.key]["name"],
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
            self.profile["comfort"][self.key]["name"],
        )

    async def async_step_comfort_slots_save(self, user_input=None):
        data = deepcopy(dict(self.profile))
        rule = data["comfort"][self.key]
        if self.slots:
            rule["slots"] = self.slots
        else:
            rule.pop("slots", None)
        try:
            return self.save(data, self.active)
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
            return self.save(data, self.active)
        return form(
            self,
            "comfort_confirm",
            [("confirm", bool, True)],
            details=self.profile["comfort"][self.key]["name"],
        )

    async def async_step_comfort(self, user_input=None):
        item = self.profile.get("comfort", {}).get(self.key, {})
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
            if not rule.get("people") and not rule.get("home_signal"):
                rule.pop("away", None)
                rule.pop("delay", None)
            state = self.hass.states.get(rule["target"])
            if state is None or "heat" not in state.attributes.get("hvac_modes", []):
                error = "heat_target"
            else:
                data.setdefault("comfort", {})[self.key or uuid4().hex] = rule
                try:
                    return self.save(data, self.active)
                except ValueError as exc:
                    error = str(exc)
        fields = [
            ("name", str, True),
            ("target", entity("climate"), True),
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
        return form(self, "comfort", fields, user_input or defaults, error)

    async def async_step_operation(self, user_input=None):
        error = detail = None
        if user_input is not None:
            active = user_input["active"]
            if not active:
                return self.save(self.profile)
            if not user_input.get("handover") or not (
                self.profile["rooms"] or self.profile.get("comfort")
            ):
                error = "handover_required"
            else:
                missing = sorted(
                    k
                    for k in input_ids(self.profile)
                    if self.hass.states.get(k) is None
                )
                empty_pumps = [
                    p["name"]
                    for p in self.profile["pumps"].values()
                    if not valves_for(self.profile, p)
                ]
                hm = any(
                    r["driver"] == "homematic" for r in self.profile["rooms"].values()
                )
                if hm and not self.hass.services.has_service(
                    "homematicip_local", "switch_set_on_time"
                ):
                    missing.append("homematicip_local.switch_set_on_time")
                for p in self.profile["pumps"].values():
                    state = self.hass.states.get(p["entity"])
                    if (
                        p["kind"] == "pressure"
                        and state
                        and state.attributes.get("unit_of_measurement") != "m"
                    ):
                        missing.append(p["entity"] + " (m)")
                found = legacy.conflicts(self.hass, self.profile)
                if missing or empty_pumps:
                    error, detail = "bindings_missing", ", ".join(missing + empty_pumps)
                elif found:
                    error, detail = "actuator_conflict", conflict_text(found)
                else:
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
            # The setback is a setpoint rule. New sensors are a new binding and
            # are checked in observation first.
            same = all(data.get(f) == self.profile.get(f) for f in ("outdoor", "flow"))
            try:
                return self.save(data, self.active and same)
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
        self.group = group
        return self.profile[group].get(self.key, {})

    def commit(self, group, values):
        key = self.key or (
            str(max(map(int, self.profile[group]), default=0) + 1)
            if group == "circuits"
            else uuid4().hex
        )
        data = deepcopy(dict(self.profile))
        old = data[group].get(key, {})
        if (
            group == "rooms"
            and "model" in old
            and all(old.get(f) == values.get(f) for f in ("sensor", "valve", "source"))
        ):
            values["model"] = old["model"]
        data[group][key] = values
        if group == "rooms" and values.get("source"):
            reg = er.async_get(self.hass).async_get(values["source"])
            if reg and reg.platform == DOMAIN:
                raise ValueError("recursive_source")
        return self.save(data)

    async def async_step_circuit(self, user_input=None):
        item = self.item("circuits")
        error = None
        if user_input is not None:
            try:
                return self.commit(
                    "circuits", dict(user_input, limit=int(user_input["limit"]))
                )
            except ValueError as exc:
                error = str(exc)
        return form(
            self,
            "circuit",
            [("name", str, True), ("limit", number(1, 10000), True)],
            user_input or {"limit": 1, **item},
            error,
        )

    def room_fields(self, setpoint=False):
        extra = (
            ("setpoint", number(5, 35, 0.1), False)
            if setpoint
            else ("source", entity("climate"), False)
        )
        return [
            ("name", str, True),
            ("circuit", choice(labels(self.profile["circuits"])), True),
            ("sensor", entity("sensor"), True),
            ("valve", entity("switch"), True),
            extra,
            (
                "advanced",
                [
                    ("driver", translated(DRIVERS, "driver"), True),
                    ("delay", number(30, 600), True),
                    ("band", number(0.05, 2, 0.05), True),
                    ("max_duty", number(0.5, 1, 0.05), True),
                    ("lookahead", bool, True),
                    ("extend", bool, True),
                ],
                True,
            ),
        ]

    def room_values(self, user_input, item):
        """Dialog values with the folded settings filled in."""
        values = {
            **ROOM_ADVANCED,
            **{k: item[k] for k in ROOM_ADVANCED if k in item},
            **flat(user_input),
        }
        values["delay"] = int(values["delay"])
        if values["driver"] == "auto":
            # Homematic IP Local switches carry a hardware timer.
            row = er.async_get(self.hass).async_get(values.get("valve") or "")
            values["driver"] = (
                "homematic" if row and row.platform == "homematicip_local" else "switch"
            )
        return values

    async def async_step_room(self, user_input=None):
        item = self.item("rooms")
        error = None
        if user_input is not None:
            user_input = flat(user_input)
            try:
                return self.commit("rooms", self.room_values(user_input, item))
            except ValueError as exc:
                error = str(exc)
        return form(
            self,
            "room",
            self.room_fields(),
            user_input or {**ROOM_ADVANCED, **item},
            error,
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
        self.key, room = next(
            ((k, r) for k, r in self.profile["rooms"].items() if r["valve"] == switch),
            (None, {}),
        )
        state = self.hass.states.get(self.legacy)
        registry = er.async_get(self.hass).async_get(switch)
        defaults = {
            **ROOM_ADVANCED,
            "name": state.attributes.get("friendly_name", self.legacy),
            "circuit": next(iter(self.profile["circuits"])),
            "driver": "homematic"
            if registry and registry.platform == "homematicip_local"
            else "switch",
            **{k: v for k, v in room.items() if k not in ("source", "model")},
            "valve": switch,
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
                result = self.commit("rooms", values)
            except ValueError as exc:
                error = str(exc)
            else:
                # Validated: carry the learned model over and set an existing
                # thermostat before the options reload the installation.
                if room and all(room[f] == values.get(f) for f in ("sensor", "valve")):
                    await self.hass.async_add_executor_job(
                        self.keep_history, room, values
                    )
                if room and not room.get("source") and "setpoint" in values:
                    unique_id = f"{self.config_entry.entry_id}_room_{self.key}_climate"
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
            self.room_fields(setpoint=True),
            user_input or defaults,
            error,
            self.legacy,
        )

    def keep_history(self, old, new):
        """Same sensor and valve: carry the learned model over to the new binding."""
        root = self.hass.config.path(DATA_DIR, self.config_entry.entry_id)
        source = room_store(Path(root), self.key, old)
        target = room_store(Path(root), self.key, new)
        if source.is_dir() and not target.exists():
            shutil.copytree(source, target)

    async def async_step_pump_type(self, user_input=None):
        if user_input is not None:
            self.pump_kind = user_input["kind"]
            return await self.async_step_pump()
        return form(
            self,
            "pump_type",
            [
                (
                    "kind",
                    choice(
                        [
                            {"value": "relay", "label": "On / Off"},
                            {"value": "pressure", "label": "Δp (m)"},
                        ]
                    ),
                    True,
                )
            ],
        )

    async def async_step_pump(self, user_input=None):
        item = self.item("pumps")
        kind = self.pump_kind or item["kind"]
        error = None
        defaults = dict(
            delay=180,
            mode_value="Normal",
            control_value="Konstantdruck",
            head_min=2.0,
            head_max=5.0,
            night_head_max=2.5,
            head_per_valve=0.3,
            night_start="21:30",
            night_end="05:00",
        )
        if user_input is not None:
            user_input = flat(user_input)
            delay = int(user_input.get("delay", item.get("delay", defaults["delay"])))
            try:
                return self.commit("pumps", dict(user_input, kind=kind, delay=delay))
            except ValueError as exc:
                error = str(exc)
        fields = [
            ("name", str, True),
            ("circuits", choice(labels(self.profile["circuits"]), True), True),
            ("entity", entity("switch" if kind == "relay" else "number"), True),
        ]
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
                    False,
                ),
                (
                    "measured",
                    [
                        ("measured_" + k, entity("sensor"), False)
                        for k in ("head", "flow", "power", "rpm")
                    ],
                    True,
                ),
            ]
        fields.append(("advanced", [("delay", number(0, 900), True)], True))
        return form(self, "pump", fields, user_input or {**defaults, **item}, error)

    def pick(self, step, error=None):
        items = [
            {"value": group + ":" + key, "label": item["name"] + " · " + group}
            for group in ("circuits", "rooms", "pumps")
            for key, item in self.profile[group].items()
        ]
        fields = [("item", choice(items), True)]
        if step == "remove":
            fields.append(("confirm", bool, True))
        return form(self, step, fields, error=error)

    async def async_step_edit(self, user_input=None):
        if user_input is None:
            return self.pick("edit")
        self.group, self.key = user_input["item"].split(":", 1)
        return await {
            "circuits": self.async_step_circuit,
            "rooms": self.async_step_room,
            "pumps": self.async_step_pump,
        }[self.group]()

    async def async_step_remove(self, user_input=None):
        if user_input is None or not user_input.get("confirm"):
            return self.pick("remove")
        group, key = user_input["item"].split(":", 1)
        data = deepcopy(dict(self.profile))
        del data[group][key]
        try:
            return self.save(data)
        except ValueError:
            return self.pick("remove", "in_use")
