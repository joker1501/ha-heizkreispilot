"""Set up a household from the UI or import a portable JSON profile."""

from copy import deepcopy
import json
from uuid import uuid4

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.core import callback
from homeassistant.helpers import selector as sel
from homeassistant.helpers import entity_registry as er

from .layout import (
    DOMAIN,
    EXTRA_FIELDS,
    SIGNAL_DOMAINS,
    blank,
    input_ids,
    validate,
    valves_for,
)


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


def form(handler, step, fields, defaults=None, error=None, details=None):
    schema = {}
    defaults = defaults or {}
    for key, field, required in fields:
        marker = vol.Required if required else vol.Optional
        if key in defaults and defaults[key] not in ("", None):
            # suggested_value also allows optional entity selectors to be cleared
            schema[marker(key, description={"suggested_value": defaults[key]})] = field
        else:
            schema[marker(key)] = field
    return handler.async_show_form(
        step_id=step,
        data_schema=vol.Schema(schema),
        errors={"base": error} if error else {},
        description_placeholders={"detail": details or ""},
    )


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
        options = ["comfort_menu", "operation"]
        if not self.active:
            options += ["environment", "circuit"]
            if self.profile["circuits"]:
                options += ["room", "pump_type", "edit", "remove"]
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_comfort_menu(self, user_input=None):
        options = ["comfort_add"]
        if not self.active:
            options.append("comfort_import")
        if self.profile.get("comfort"):
            options.extend(
                [
                    "comfort_edit",
                    "comfort_rules_pick",
                    "comfort_radiator_pick",
                    "comfort_remove",
                ]
            )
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

    async def async_step_comfort_edit(self, user_input=None):
        if user_input is None:
            return self.comfort_picker("comfort_edit")
        self.key = user_input["item"]
        return await self.async_step_comfort()

    async def async_step_comfort_rules_pick(self, user_input=None):
        if user_input is None:
            return self.comfort_picker("comfort_rules_pick")
        self.key = user_input["item"]
        return await self.async_step_comfort_rules()

    async def async_step_comfort_rules(self, user_input=None):
        item = self.profile["comfort"][self.key]
        error = None
        if user_input is not None:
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
            data["comfort"][self.key] = rule
            try:
                return self.save(data, self.active)
            except ValueError as exc:
                error = str(exc)
        signal = entity(*SIGNAL_DOMAINS)
        fields = [
            ("home_signal", signal, False),
            ("away", number(5, 35, 0.1), False),
            ("delay", number(0, 1440), False),
            ("guest", signal, False),
            ("schedule", entity("schedule"), False),
            ("scheduled", number(5, 35, 0.1), False),
            ("manual", signal, False),
            ("manual_value", entity("input_number", "number"), False),
            ("device", signal, False),
            ("device_temp", number(5, 35, 0.1), False),
            ("device_start", str, False),
            ("device_end", str, False),
            ("boost", signal, False),
            ("boost_temp", number(5, 35, 0.1), False),
            ("boost_minutes", number(1, 240), False),
            (
                "windows",
                sel.EntitySelector(
                    sel.EntitySelectorConfig(domain="binary_sensor", multiple=True)
                ),
                False,
            ),
            ("window_temp", number(5, 35, 0.1), False),
            ("window_minutes", number(0, 30), False),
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
                **item,
            },
            error,
            item["name"],
        )

    async def async_step_comfort_radiator_pick(self, user_input=None):
        if user_input is None:
            return self.comfort_picker("comfort_radiator_pick")
        self.key = user_input["item"]
        return await self.async_step_comfort_radiator()

    async def async_step_comfort_radiator(self, user_input=None):
        item = self.profile["comfort"][self.key]
        defaults = {"band": 0.25, "limit": 3, "timeout": 60, **item.get("radiator", {})}
        error = None
        if user_input is not None:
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
            ("band", number(0.1, 1, 0.05), False),
            ("limit", number(0.5, 5, 0.5), False),
            ("timeout", number(10, 180), False),
            ("input", entity("number"), False),
            ("selector", entity("select"), False),
        ]
        return form(
            self,
            "comfort_radiator",
            fields,
            user_input or defaults,
            error,
            item["name"],
        )

    async def async_step_comfort_remove(self, user_input=None):
        if user_input is None:
            return self.comfort_picker("comfort_remove")
        self.key = user_input["item"]
        return await self.async_step_comfort_confirm()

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
        defaults = {"home": 21, "away": 19, "delay": 30, **item}
        error = None
        if user_input is not None:
            data = deepcopy(dict(self.profile))
            rule = {
                **{
                    k: item[k]
                    for k in EXTRA_FIELDS | {"away", "delay", "radiator"}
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
            ("reference", entity("climate"), False),
            (
                "people",
                sel.EntitySelector(
                    sel.EntitySelectorConfig(domain="person", multiple=True)
                ),
                False,
            ),
            ("away", number(5, 35, 0.1), False),
            ("delay", number(0, 1440), False),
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
                if missing or empty_pumps:
                    error, detail = "bindings_missing", ", ".join(missing + empty_pumps)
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
        error = None
        if user_input is not None:
            data = deepcopy(dict(self.profile))
            for field in ("outdoor", "flow"):
                data.pop(field, None)
            data.update(user_input)
            try:
                return self.save(data)
            except ValueError as exc:
                error = str(exc)
        return form(
            self,
            "environment",
            [(k, entity("sensor"), False) for k in ("outdoor", "flow")],
            user_input if user_input is not None else self.profile,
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

    async def async_step_room(self, user_input=None):
        item = self.item("rooms")
        error = None
        if user_input is not None:
            try:
                return self.commit(
                    "rooms", dict(user_input, delay=int(user_input["delay"]))
                )
            except ValueError as exc:
                error = str(exc)
        fields = [
            ("name", str, True),
            ("circuit", choice(labels(self.profile["circuits"])), True),
            ("sensor", entity("sensor"), True),
            ("valve", entity("switch"), True),
            (
                "driver",
                choice(
                    [
                        {"value": "switch", "label": "Switch"},
                        {"value": "homematic", "label": "Homematic IP Local (ON_TIME)"},
                    ]
                ),
                True,
            ),
            ("source", entity("climate"), False),
            ("delay", number(30, 600), True),
            ("band", number(0.05, 2, 0.05), True),
            ("max_duty", number(0.5, 1, 0.05), True),
            ("extend", bool, True),
        ]
        return form(
            self,
            "room",
            fields,
            user_input
            or {
                "delay": 180,
                "band": 0.25,
                "max_duty": 0.9,
                "extend": False,
                "driver": "switch",
                **item,
            },
            error,
        )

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
        if user_input is not None:
            try:
                return self.commit(
                    "pumps", dict(user_input, kind=kind, delay=int(user_input["delay"]))
                )
            except ValueError as exc:
                error = str(exc)
        fields = [
            ("name", str, True),
            ("circuits", choice(labels(self.profile["circuits"]), True), True),
            ("entity", entity("switch" if kind == "relay" else "number"), True),
            ("delay", number(0, 900), True),
        ]
        if kind == "pressure":
            fields += [
                (k, entity("sensor", "select"), True) for k in ("mode", "control")
            ]
            fields += [(k, str, True) for k in ("mode_value", "control_value")]
            fields += [
                (k, number(0.1, 50, 0.1), True)
                for k in ("head_min", "head_max", "night_head_max")
            ]
            fields += [
                ("head_per_valve", number(0, 5, 0.1), True),
                ("night_start", str, True),
                ("night_end", str, True),
            ]
            fields += [
                ("measured_" + k, entity("sensor"), False)
                for k in ("head", "flow", "power", "rpm")
            ]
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
