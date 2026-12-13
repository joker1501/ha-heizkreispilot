"""Boot an isolated HA and exercise the real setup, options and climate platforms."""

import asyncio
from copy import deepcopy
import importlib
import json
import logging
from pathlib import Path
import shutil
import tempfile
import types

from homeassistant import bootstrap, runner
from homeassistant.components import persistent_notification
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.util.yaml import parse_yaml
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "heizkreispilot"


class Warnings(logging.Handler):
    """Collect HA warnings about this integration, e.g. deprecated entity APIs."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.messages = []

    def emit(self, record):
        message = record.getMessage()
        if DOMAIN in message and "has not been tested" not in message:
            self.messages.append(message)


async def run(folder):
    hass = await bootstrap.async_setup_hass(
        runner.RuntimeConfig(config_dir=str(folder), skip_pip=True)
    )
    assert hass is not None
    # Attach after bootstrap so HA still installs its own console logging.
    warnings = Warnings()
    logging.getLogger().addHandler(warnings)
    await hass.async_start()
    try:
        assert not hass.config.recovery_mode
        hass.states.async_set("sensor.test_room", "18.0", {"unit_of_measurement": "°C"})
        hass.states.async_set("switch.test_valve", "off")
        hass.states.async_set("switch.test_pump", "off")
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        assert flow["step_id"] == "user", flow
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"name": "Test house"}
        )
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        entry = result["result"]
        assert entry.state == ConfigEntryState.LOADED, entry.state

        configure = hass.config_entries.options.async_configure

        async def open_step(*steps):
            """Walk the menus of a fresh options dialog."""
            flow = await hass.config_entries.options.async_init(entry.entry_id)
            for step in steps:
                flow = await configure(flow["flow_id"], {"next_step_id": step})
            return flow

        def names(devices):
            return sorted(device.name for device in devices)

        async def edit(steps, values, step=None):
            form = await open_step(*steps)
            assert form["step_id"] == (step or steps[-1]), form
            done = await configure(form["flow_id"], values)
            assert done["type"] == "create_entry", done
            await hass.async_block_till_done()
            assert entry.state == ConfigEntryState.LOADED

        # Three entries; a new installation offers what can be added.
        menu = await hass.config_entries.options.async_init(entry.entry_id)
        assert menu["menu_options"] == [
            "rooms",
            "heating",
            "operation",
            "dashboard",
        ], menu
        menu = await open_step("rooms")
        assert list(menu["menu_options"]) == [
            "room_add",
            "radiator_add",
            "migrate",
            "comfort_import",
        ], menu
        # The first room brings its manifold along and needs no circuit choice.
        form = await open_step("rooms", "room_add")
        fields = [str(key) for key in form["data_schema"].schema]
        assert fields == [
            "name",
            "sensor",
            "valve",
            "more_valves",
            "setpoint",
            "limit",
            "advanced",
        ], fields
        advanced = form["data_schema"].schema["advanced"]
        assert advanced.options == {"collapsed": True}, advanced.options
        # Folded settings keep their defaults; the driver follows the valve entity.
        await edit(
            ("rooms", "room_add"),
            dict(
                name="Test room",
                sensor="sensor.test_room",
                valve="switch.test_valve",
                setpoint=20.5,
                limit=2,
                advanced={},
            ),
            "room",
        )
        profile = entry.options["profile"]
        assert profile["circuits"] == {"1": {"name": "Circuit 1", "limit": 2}}, profile
        room_key, room = next(iter(profile["rooms"].items()))
        assert room["driver"] == "switch" and room["lookahead"] is True, room
        assert (room["delay"], room["band"], room["max_duty"]) == (180, 0.25, 0.9)
        assert (room["circuit"], room["setpoint"]) == ("1", 20.5), room
        # Pumps and circuits sit in one menu; one circuit needs no choice either.
        menu = await open_step("heating")
        assert list(menu["menu_options"]) == [
            "environment",
            "pump_relay",
            "pump_pressure",
            "open_circuit_1",
            "circuit_add",
        ], menu
        await edit(
            ("heating", "pump_relay"),
            {"name": "Pump", "entity": "switch.test_pump", "advanced": {}},
            "pump",
        )
        pump_key, pump = next(iter(entry.options["profile"]["pumps"].items()))
        assert (pump["kind"], pump["circuits"], pump["delay"]) == ("relay", ["1"], 180)
        form = await open_step("heating", "open_circuit_1")
        done = await configure(
            form["flow_id"], {"name": "Circuit 1", "limit": 2, "remove": True}
        )
        assert done["errors"] == {"base": "in_use"}, done
        await edit(
            ("heating", "open_pump_" + pump_key),
            {
                "name": "Pump",
                "entity": "switch.test_pump",
                "advanced": {},
                "remove": True,
            },
            "pump",
        )
        assert entry.options["profile"]["pumps"] == {}
        # With a second circuit rooms and pumps ask for it; a pump serves all.
        await edit(
            ("heating", "circuit_add"), {"name": "Upstairs", "limit": 1}, "circuit"
        )
        menu = await open_step("rooms")
        assert menu["menu_options"]["open_room_" + room_key] == "Test room · Circuit 1"
        form = await open_step("rooms", "room_add")
        fields = [str(key) for key in form["data_schema"].schema]
        assert "circuit" in fields and "limit" not in fields, fields
        form = await open_step("heating", "pump_relay")
        served = next(key for key in form["data_schema"].schema if key == "circuits")
        assert served.description == {"suggested_value": ["1", "2"]}, served.description
        await edit(
            ("heating", "open_circuit_2"),
            {"name": "Upstairs", "limit": 1, "remove": True},
            "circuit",
        )
        assert list(entry.options["profile"]["circuits"]) == ["1"]
        # The night setback of the heat source is one entry for all floor rooms.
        await edit(
            ("heating", "environment"),
            {
                "setback": {
                    "setback_delta": 1,
                    "setback_start": "21:00:00",
                    "setback_end": "05:00:00",
                },
                "sensors": {},
            },
        )
        assert entry.options["profile"]["setback"] == {
            "start": "21:00",
            "end": "05:00",
            "delta": 1.0,
        }
        registry = er.async_get(hass)
        entries = er.async_entries_for_config_entry(registry, entry.entry_id)
        thermostat = next(row.entity_id for row in entries if row.domain == "climate")
        # The temperature of the dialog is the first setpoint.
        state = hass.states.get(thermostat)
        assert state.state == "heat" and state.attributes["temperature"] == 20.5, state
        await hass.services.async_call(
            "climate",
            "set_temperature",
            {"entity_id": thermostat, "temperature": 21},
            blocking=True,
        )
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": thermostat, "hvac_mode": "heat"},
            blocking=True,
        )
        state = hass.states.get(thermostat)
        assert state.state == "heat" and state.attributes["temperature"] == 21, state
        assert (
            hass.states.get("switch.test_valve").state == "off"
            and not entry.runtime_data.active
        )
        # A room is set up from its own menu; the first rule creates its profile.
        room_steps = ("rooms", "open_room_" + room_key)
        flow = await open_step(*room_steps)
        assert flow["type"] == "menu" and flow["step_id"] == "room_menu", flow
        assert flow["menu_options"] == [
            "room",
            "comfort",
            "comfort_slots_open",
            "comfort_rules",
            "comfort_more",
            "room_remove",
        ], flow
        assert flow["description_placeholders"]["detail"].startswith("Test room · "), (
            flow
        )
        flow = await configure(flow["flow_id"], {"next_step_id": "comfort"})
        assert [str(key) for key in flow["data_schema"].schema] == [
            "home",
            "people",
            "away",
            "delay",
            "advanced",
        ], flow
        result = await configure(flow["flow_id"], {"home": 22.5, "advanced": {}})
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        rule = next(iter(entry.options["profile"]["comfort"].values()))
        assert (rule["name"], rule["target"]) == ("Test room", thermostat), rule
        await entry.runtime_data.comfort.update(None)
        reports = list(entry.runtime_data.reports.values())
        assert any(report.get("target_celsius") == 22.5 for report in reports)
        assert hass.states.get(thermostat).attributes["temperature"] == 21
        # Room and profile are one device.
        devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        assert names(devices) == ["Test house", "Test room"], devices
        # An installation from before that: the sensors return to the room.
        profile_key = next(iter(entry.options["profile"]["comfort"]))
        former = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}_comfort_{profile_key}")},
            name="Test room",
        )
        moved = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_comfort_{profile_key}_phase"
        )
        registry.async_update_entity(moved, device_id=former.id)
        # An alarm notification of that time is cleared as well.
        leftover = f"{DOMAIN}_{entry.entry_id}_heating_fbh_{room_key}_sensor"
        persistent_notification.async_create(hass, "old", notification_id=leftover)
        cleared = []
        gone = persistent_notification.async_register_callback(
            hass, lambda kind, notes: cleared.append((kind, set(notes)))
        )
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        gone()
        assert any(leftover in item[1] for item in cleared if item[0] == "removed")
        devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        assert names(devices) == ["Test house", "Test room"], devices
        room_device = next(d for d in devices if d.name == "Test room")
        assert registry.async_get(moved).device_id == room_device.id
        assert registry.async_get(moved).entity_id == moved
        flow = await open_step(*room_steps)
        assert "comfort_reset" in flow["menu_options"], flow
        # The two rule dialogs leave each other's rules alone.
        await edit(
            (*room_steps, "comfort_more"),
            {
                "presence": {},
                "schedule": {},
                "manual": {},
                "device": {"device": "input_boolean.cinema", "device_temp": 24.5},
            },
        )
        sections = {"windows": {}, "boost": {}, "override": {}}
        await edit(
            (*room_steps, "comfort_rules"),
            {
                "override": {},
                "boost": {
                    "boost": "switch.fan",
                    "boost_temp": 26,
                    "boost_minutes": 30,
                },
                "windows": {
                    "windows": ["binary_sensor.window"],
                    "window_temp": 12,
                    "window_minutes": 0,
                },
            },
        )
        rule = next(iter(entry.options["profile"]["comfort"].values()))
        assert rule["device_temp"] == 24.5 and rule["boost_temp"] == 26, rule
        hass.states.async_set("input_boolean.cinema", "on")
        hass.states.async_set("switch.fan", "off")
        hass.states.async_set("switch.fan", "on")
        await hass.async_block_till_done()
        await entry.runtime_data.comfort.update(None)
        configured = er.async_entries_for_config_entry(registry, entry.entry_id)
        phase = next(
            row.entity_id for row in configured if row.unique_id.endswith("_phase")
        )
        finish = next(
            row.entity_id for row in configured if row.unique_id.endswith("_boost_end")
        )
        assert hass.states.get(phase).state == "boost"
        assert hass.states.get(finish).state not in ("unknown", "unavailable")
        hass.states.async_set("binary_sensor.window", "on")
        await entry.runtime_data.comfort.update(None)
        assert hass.states.get(phase).state == "window"
        assert hass.states.get(thermostat).attributes["temperature"] == 21
        hass.states.async_set(
            "climate.test_radiator",
            "heat",
            {
                "hvac_modes": ["heat", "off"],
                "temperature": 19,
                "current_temperature": 18,
            },
        )
        flow = await open_step("rooms", "radiator_add")
        assert flow["step_id"] == "comfort", flow
        result = await configure(
            flow["flow_id"],
            {
                "name": "Test radiator",
                "target": "climate.test_radiator",
                "home": 21,
                "advanced": {},
            },
        )
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        radiator_key = next(
            key
            for key, rule in entry.options["profile"]["comfort"].items()
            if rule["target"] == "climate.test_radiator"
        )

        async def open_profile(step):
            """A radiator thermostat has its own entry beside the rooms."""
            flow = await open_step("rooms", "open_profile_" + radiator_key)
            assert flow["step_id"] == "room_menu", flow
            assert "comfort_radiator" in flow["menu_options"], flow
            return await configure(flow["flow_id"], {"next_step_id": step})

        flow = await open_profile("comfort_radiator")
        assert flow["step_id"] == "comfort_radiator", flow
        result = await configure(
            flow["flow_id"],
            {"sensor": "sensor.test_room", "aqara": {}, "advanced": {}},
        )
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()

        def feedback():
            return entry.options["profile"]["comfort"][radiator_key]["radiator"]

        assert feedback()["timeout"] == 180 and entry.minor_version == 2, entry
        # An entry of 0.8.0 kept the former default of 60 minutes.
        old = deepcopy(dict(entry.options))
        old["profile"]["comfort"][radiator_key]["radiator"]["timeout"] = 60
        hass.config_entries.async_update_entry(entry, options=old, minor_version=1)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert feedback()["timeout"] == 180 and entry.minor_version == 2, entry
        await entry.runtime_data.comfort.update(None)
        configured = er.async_entries_for_config_entry(registry, entry.entry_id)
        command = next(
            row.entity_id
            for row in configured
            if row.unique_id.endswith("_radiator_target")
        )
        assert float(hass.states.get(command).state) > 21
        assert hass.states.get("climate.test_radiator").attributes["temperature"] == 19
        # Profile attributes sit on the target sensor only, radiator details on the
        # corrected command; values that follow every reading are not recorded.
        target = next(
            row.entity_id
            for row in configured
            if row.unique_id == f"{entry.entry_id}_comfort_{radiator_key}_status"
        )
        target_state, command_state = hass.states.get(target), hass.states.get(command)
        assert target_state.attributes["phase"] and not any(
            key.startswith("radiator_") for key in target_state.attributes
        ), target_state
        assert command_state.attributes["radiator_room_celsius"] == 18, command_state
        assert {"radiator_room_celsius", "radiator_head_celsius"} <= (
            command_state.state_info["unrecorded_attributes"]
        )
        assert "phase" not in hass.states.get(phase).attributes
        room_state = next(
            hass.states.get(row.entity_id)
            for row in configured
            if row.unique_id.endswith("_status") and "_room_" in row.unique_id
        )
        assert "predicted_min" in room_state.state_info["unrecorded_attributes"]

        def suggested(schema):
            """Prefilled values, nested like the sections of the dialog."""
            values = {}
            for key, field in schema.schema.items():
                if hasattr(field, "schema") and hasattr(field, "options"):
                    values[key.schema] = suggested(field.schema)
                elif key.description and "suggested_value" in key.description:
                    values[key.schema] = key.description["suggested_value"]
                elif callable(getattr(key, "default", None)):
                    values[key.schema] = key.default()
            return values

        # A change at the radiator is held and survives a reload.
        flow = await open_profile("comfort_rules")
        result = await configure(
            flow["flow_id"], {**sections, "override": {"override_minutes": 45}}
        )
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        await entry.runtime_data.comfort.update(None)
        radiator = dict(hass.states.get("climate.test_radiator").attributes)
        hass.states.async_set(
            "climate.test_radiator", "heat", dict(radiator, temperature=23)
        )
        await entry.runtime_data.comfort.update(None)
        report = entry.runtime_data.reports["comfort_" + radiator_key]
        assert report["phase"] == "override" and report["target_celsius"] == 23, report
        configured = er.async_entries_for_config_entry(registry, entry.entry_id)
        override_end = next(
            row.entity_id
            for row in configured
            if row.unique_id.endswith(f"{radiator_key}_override_end")
        )
        assert hass.states.get(override_end).state not in ("unknown", "unavailable")

        # Time windows have their own dialog; the override outlasts the reload.
        flow = await open_profile("comfort_slots_open")
        assert flow["type"] == "menu" and flow["step_id"] == "comfort_slots", flow
        flow = await configure(flow["flow_id"], {"next_step_id": "comfort_slot_add"})
        assert flow["step_id"] == "comfort_slot", flow
        flow = await configure(
            flow["flow_id"],
            {
                "days": ["sat", "mon"],
                "start": "06:30:00",
                "end": "07:00:00",
                "temperature": 22,
            },
        )
        assert (
            "Mon, Sat · 06:30–07:00 · 22.0 °C"
            in flow["description_placeholders"]["detail"]
        ), flow
        result = await configure(
            flow["flow_id"], {"next_step_id": "comfort_slots_save"}
        )
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        assert entry.options["profile"]["comfort"][radiator_key]["slots"] == [
            {
                "days": ["mon", "sat"],
                "start": "06:30",
                "end": "07:00",
                "temperature": 22.0,
            }
        ]
        await entry.runtime_data.comfort.update(None)
        report = entry.runtime_data.reports["comfort_" + radiator_key]
        assert report["phase"] == "override", report

        # The device's own weekly program raises a repair issue.
        issues = ir.async_get(hass)
        program = "device_program_" + radiator_key
        hass.states.async_set(
            "climate.test_radiator", "auto", dict(radiator, temperature=23)
        )
        await entry.runtime_data.comfort.update(None)
        assert issues.async_get_issue(DOMAIN, program), program
        hass.states.async_set(
            "climate.test_radiator", "heat", dict(radiator, temperature=23)
        )
        await entry.runtime_data.comfort.update(None)
        assert not issues.async_get_issue(DOMAIN, program)

        # The YAML generic thermostat still switches the room valve.
        conflict = "actuator_conflict_test_valve"
        assert issues.async_get_issue(DOMAIN, conflict), list(issues.issues)
        fault = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, f"{entry.entry_id}_hub_problem"
        )
        assert hass.states.get(fault).state == "on", hass.states.get(fault)
        # An alarm of the controllers is still shown after an HA restart; the
        # other issues are checked anew at every start.
        entry.runtime_data.sync_alarm(None, "fbh_valve_test_valve", "stuck")
        alarm = issues.async_get_issue(DOMAIN, "alarm_heating_fbh_valve_test_valve")
        assert alarm.is_persistent and alarm.active, alarm
        entry.runtime_data.sync_alarm(None, "fbh_valve_test_valve", None)
        assert not issues.async_get_issue(DOMAIN, conflict).is_persistent
        # The dashboard template holds the card; the card finds the rooms itself.
        form = await open_step("dashboard")
        text = suggested(form["data_schema"])["yaml"]
        (view,) = parse_yaml(text)["views"]
        assert view["cards"] == [{"type": "custom:heizkreispilot-card"}], view
        setback = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_hub_setback"
        )
        assert hass.states.get(setback).state == "21:00–05:00 · −1 °C"
        before = dict(entry.options)
        done = await configure(form["flow_id"], {"yaml": text})
        assert done["type"] == "create_entry" and entry.options == before, done

        # The card is served and loaded together with the frontend.
        api = importlib.import_module(f"custom_components.{DOMAIN}.api")
        urls = hass.data[DATA_EXTRA_MODULE_URL].urls
        assert any(url.startswith(api.CARD_URL + "?v=") for url in urls), urls
        assert api.CARD_FILE.is_file()

        class Connection:
            """What a browser would receive."""

            def __init__(self, admin=True):
                self.user = types.SimpleNamespace(is_admin=admin)
                self.subscriptions = {}
                self.replies = []

            def send_result(self, ident, result=None):
                self.replies.append(("ok", result))

            def send_error(self, ident, code, message, **details):
                self.replies.append((code, message))

            def send_message(self, message):
                self.replies.append(("event", message["event"]))

        async def card_save(**changes):
            connection = Connection()
            api.save(hass, connection, {"id": 1, "type": DOMAIN + "/save", **changes})
            await hass.async_block_till_done()
            return connection.replies[-1]

        # It learns of every room with entities that exist, also without rights.
        viewer = Connection(admin=False)
        api.subscribe(hass, viewer, {"id": 7, "type": DOMAIN + "/subscribe"})
        shown = viewer.replies[-1][1]
        assert shown["loaded"] and not shown["admin"], shown
        tiles = {room["id"]: room for room in shown["rooms"]}
        assert list(tiles) == ["room_" + room_key, "rule_" + radiator_key], tiles
        tile = tiles["room_" + room_key]
        assert (tile["kind"], tile["climate"]) == ("floor", thermostat), tile
        for room in tiles.values():
            for field in ("climate", "phase", "target"):
                assert hass.states.get(room[field]), (field, room)
        assert hass.states.get(tile["decision"]) and hass.states.get(shown["problem"])
        try:
            api.save(hass, viewer, {"id": 8, "type": DOMAIN + "/save", "rooms": {}})
            raise AssertionError("a viewer changed settings")
        except Unauthorized:
            pass

        # Temperatures and times of a room are stored while everything runs on.
        running = entry.runtime_data
        times = [{"days": ["sun", "sat"], "start": "08:00", "end": "22:00"}]
        times[0]["temperature"] = 22.5
        reply = await card_save(
            rooms={"rule_" + radiator_key: {"home": 20.5, "slots": times}}
        )
        assert reply == ("ok", None), reply
        stored = entry.options["profile"]["comfort"][radiator_key]
        assert stored["home"] == 20.5 and stored["slots"][0]["days"] == ["sat", "sun"]
        assert stored["override_minutes"] == 45 and stored["radiator"], stored
        assert entry.runtime_data is running and running.profile is not profile
        assert viewer.replies[-1][1]["rooms"][1]["settings"]["home"] == 20.5
        for wrong, code in (
            ({"rule_" + radiator_key: {"home": 50}}, "numeric_range"),
            ({"rule_" + radiator_key: {"target": "climate.x"}}, "invalid_profile"),
            ({"room_missing": {"home": 20}}, "invalid_profile"),
        ):
            assert (await card_save(rooms=wrong))[0] == code, (wrong, code)
        assert entry.options["profile"]["comfort"][radiator_key] == stored

        # Boost and back to plan are services; a boost outlasts a reload.
        radiator_report = "comfort_" + radiator_key
        radiator_only = {"entity_id": ["climate.test_radiator"]}
        await hass.services.async_call(DOMAIN, "resume", {}, blocking=True)
        assert running.reports[radiator_report]["phase"] != "override"
        await hass.services.async_call(
            DOMAIN, "boost", {**radiator_only, "minutes": 20}, blocking=True
        )
        report = running.reports[radiator_report]
        assert (report["phase"], report["target_celsius"]) == ("boost", 22.5), report
        assert report["boost_remaining_minutes"] == 20, report
        # The night setback belongs to the valve control, which starts anew.
        night = {"start": "21:00", "end": "05:00", "delta": 1}
        reply = await card_save(setback={**night, "delta": 1.5})
        assert reply == ("ok", None) and entry.runtime_data is not running, reply
        assert hass.states.get(setback).state == "21:00–05:00 · −1.5 °C"
        assert viewer.replies[-1][1]["setback"]["delta"] == 1.5, viewer.replies[-1]
        await entry.runtime_data.comfort.update(None)
        assert entry.runtime_data.reports[radiator_report]["phase"] == "boost"
        await hass.services.async_call(DOMAIN, "resume", radiator_only, blocking=True)
        assert entry.runtime_data.reports[radiator_report]["phase"] != "boost"
        assert (await card_save(setback=night)) == ("ok", None)
        # A boost trigger chosen in the card starts the boost of that room.
        hass.states.async_set("input_boolean.party", "off")
        party = {"rule_" + radiator_key: {"boost": "input_boolean.party"}}
        assert (await card_save(rooms=party)) == ("ok", None)
        chosen = entry.options["profile"]["comfort"][radiator_key]
        assert chosen["boost"] == "input_boolean.party", chosen
        assert (chosen["boost_temp"], chosen["boost_minutes"]) == (22.5, 60), chosen
        assert registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_comfort_{radiator_key}_boost_end"
        )
        hass.states.async_set("input_boolean.party", "on")
        await hass.async_block_till_done()
        await entry.runtime_data.comfort.update(None)
        report = entry.runtime_data.reports[radiator_report]
        assert (report["phase"], report["boost_remaining_minutes"]) == ("boost", 60)
        party = {"rule_" + radiator_key: {"boost": None}}
        assert (await card_save(rooms=party)) == ("ok", None)
        assert "boost" not in entry.options["profile"]["comfort"][radiator_key]
        await hass.services.async_call(DOMAIN, "resume", radiator_only, blocking=True)
        assert entry.runtime_data.reports[radiator_report]["phase"] != "boost"
        # Device comfort is set in the card and taken over while all runs on.
        hass.states.async_set("media_player.beamer", "off")
        running = entry.runtime_data
        cinema = {"device": "media_player.beamer", "device_temp": 24}
        evening = {"device_start": "22:00", "device_end": "01:00"}
        reply = await card_save(rooms={"rule_" + radiator_key: {**cinema, **evening}})
        assert reply == ("ok", None), reply
        chosen = entry.options["profile"]["comfort"][radiator_key]
        assert {**chosen, **cinema, **evening} == chosen, chosen
        assert entry.runtime_data is running
        for wrong, code in (
            ({"device": "media_player.gone"}, "unknown_entity"),
            ({"device": thermostat}, "invalid_entity"),
            ({"device_temp": 40}, "numeric_range"),
            ({"device_end": None}, "invalid_time"),
        ):
            reply = await card_save(rooms={"rule_" + radiator_key: wrong})
            assert reply[0] == code, (wrong, reply)
        assert entry.options["profile"]["comfort"][radiator_key] == chosen
        all_day = {"device_start": None, "device_end": None}
        assert (await card_save(rooms={"rule_" + radiator_key: all_day}))[0] == "ok"
        hass.states.async_set("media_player.beamer", "playing")
        await hass.async_block_till_done()
        await running.comfort.update(None)
        report = running.reports[radiator_report]
        assert (report["phase"], report["target_celsius"]) == ("device", 24), report
        gone = {"rule_" + radiator_key: {"device": None}}
        assert (await card_save(rooms=gone)) == ("ok", None)
        left = entry.options["profile"]["comfort"][radiator_key]
        assert not [field for field in left if field.startswith("device")], left
        await running.comfort.update(None)
        assert running.reports[radiator_report]["phase"] != "device"
        try:
            await hass.services.async_call(
                DOMAIN, "boost", {"entity_id": ["climate.unknown"]}, blocking=True
            )
            raise AssertionError("boost of a thermostat without rules")
        except ServiceValidationError as exc:
            assert exc.translation_key == "no_rules", exc
        # Plus and minus of a tile: a room that follows a plan holds the value
        # for a while, a room with one fixed temperature keeps it.
        hass.states.async_set("binary_sensor.window", "off")
        room_rule = next(
            key
            for key, rule in entry.options["profile"]["comfort"].items()
            if rule["target"] == thermostat
        )
        choose = {"entity_id": thermostat, "temperature": 23}
        await hass.services.async_call(DOMAIN, "set_temperature", choose, blocking=True)
        report = entry.runtime_data.reports["comfort_" + room_rule]
        assert (report["phase"], report["target_celsius"]) == ("override", 23), report
        assert report["override_remaining_minutes"] == 120, report
        assert hass.states.get(thermostat).attributes["temperature"] == 23
        assert entry.options["profile"]["comfort"][room_rule]["home"] != 23
        planned = deepcopy(dict(entry.options))
        fixed = deepcopy(planned)
        rule = fixed["profile"]["comfort"][room_rule]
        fixed["profile"]["comfort"][room_rule] = {
            k: rule[k] for k in ("name", "target", "home")
        }
        hass.config_entries.async_update_entry(entry, options=fixed)
        await hass.async_block_till_done()
        running = entry.runtime_data
        choose["temperature"] = 22.5
        await hass.services.async_call(DOMAIN, "set_temperature", choose, blocking=True)
        await hass.async_block_till_done()
        assert entry.options["profile"]["comfort"][room_rule]["home"] == 22.5
        assert entry.runtime_data is running, "a new temperature restarted the control"
        report = running.reports["comfort_" + room_rule]
        assert (report["phase"], report["target_celsius"]) == ("fixed", 22.5), report
        assert hass.states.get(thermostat).attributes["temperature"] == 22.5
        try:
            await hass.services.async_call(
                DOMAIN, "set_temperature", {**choose, "temperature": 50}, blocking=True
            )
            raise AssertionError("a temperature outside the range was taken")
        except ServiceValidationError as exc:
            assert exc.translation_key == "temperature_range", exc
        hass.config_entries.async_update_entry(entry, options=planned)
        await hass.async_block_till_done()
        hass.states.async_set("binary_sensor.window", "on")
        await entry.runtime_data.comfort.update(None)
        # Active control needs the confirmation and the checks of the dialog.
        assert (await card_save(active=True))[0] == "handover_required"
        code, detail = await card_save(active=True, handover=True)
        assert code == "actuator_conflict" and "thermostat_ki_test" in detail, detail
        assert entry.options["active"] is False
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await configure(flow["flow_id"], {"next_step_id": "operation"})
        flow = await configure(flow["flow_id"], {"active": True, "handover": True})
        assert flow["errors"] == {"base": "actuator_conflict"}, flow
        assert (
            "climate.thermostat_ki_test" in flow["description_placeholders"]["detail"]
        )
        flow = await open_step("rooms", "migrate")
        flow = await configure(flow["flow_id"], {"item": "climate.thermostat_ki_test"})
        assert flow["step_id"] == "migrate_room", flow
        values = suggested(flow["data_schema"])
        assert values["advanced"]["driver"] == "switch", values
        assert values["sensor"] == "sensor.test_room", values
        assert values["valve"] == "switch.test_valve" and values["setpoint"] == 21.5
        assert values["name"] == "Test room", values
        result = await configure(flow["flow_id"], values)
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        assert len(entry.options["profile"]["rooms"]) == 1
        assert hass.states.get(thermostat).attributes["temperature"] == 21.5
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": "climate.thermostat_ki_test", "hvac_mode": "off"},
            blocking=True,
        )
        entry.runtime_data.check_conflicts()
        assert not issues.async_get_issue(DOMAIN, conflict)
        await hass.async_block_till_done()
        assert hass.states.get(fault).state == "off", hass.states.get(fault)
        diagnostics = importlib.import_module(f"custom_components.{DOMAIN}.diagnostics")
        report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        json.dumps(report)
        assert set(report["models"]) == set(entry.options["profile"]["rooms"])
        assert report["active"] is False and report["reports"]
        store = Path(hass.config.path("heizkreispilot_data"))
        assert (store / entry.entry_id / "delays.json").exists()
        # A pressure pump offers from which difference its setpoint is rewritten.
        form = await open_step("heating", "pump_pressure")
        folded = suggested(form["data_schema"])["advanced"]
        assert folded == {"delay": 180, "deadband": 0.3}, folded
        # Under active control the dialogs stay complete. A change of what is
        # read or switched is checked like the handover and keeps the mode.
        for target in (thermostat, "climate.test_radiator"):
            state = hass.states.get(target)
            hass.states.async_set(target, "off", dict(state.attributes))
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": thermostat, "hvac_mode": "off"},
            blocking=True,
        )
        await edit(("operation",), {"active": True, "handover": True})
        assert entry.options["active"] is True, entry.options
        flow = await open_step(*room_steps)
        assert flow["menu_options"][0] == "room", flow
        assert flow["menu_options"][-1] == "room_remove", flow
        # HA fills no placeholders into a menu title: the name is in the text.
        assert flow["description_placeholders"]["detail"].startswith("Test room · ")
        assert "room_add" in (await open_step("rooms"))["menu_options"]
        flow = await open_step("heating")
        assert flow["type"] == "menu" and "pump_relay" in flow["menu_options"], flow
        hass.states.async_set("sensor.other_room", "21", {"unit_of_measurement": "°C"})
        form = await open_step(*room_steps, "room")
        values = suggested(form["data_schema"])
        values["advanced"] = {
            k: v for k, v in values["advanced"].items() if v is not None
        }
        done = await configure(
            form["flow_id"], {**values, "sensor": "sensor.other_room"}
        )
        assert done["type"] == "create_entry", done
        await hass.async_block_till_done()
        (room,) = entry.options["profile"]["rooms"].values()
        assert room["sensor"] == "sensor.other_room" and entry.options["active"], room
        # A room with several loops: further valves need their places at the
        # manifold and have to exist like every other switched entity.
        hass.states.async_set("switch.test_valve_2", "off")
        hass.states.async_set("switch.test_valve_3", "off")
        wide = {**values, "sensor": "sensor.other_room"}
        form = await open_step(*room_steps, "room")
        refused = await configure(
            form["flow_id"],
            {**wide, "more_valves": ["switch.test_valve_2", "switch.test_valve_3"]},
        )
        assert refused["errors"] == {"base": "limit_below_valves"}, refused
        refused = await configure(
            form["flow_id"], {**wide, "more_valves": ["switch.test_valve"]}
        )
        assert refused["errors"] == {"base": "duplicate_entity"}, refused
        refused = await configure(
            form["flow_id"], {**wide, "more_valves": ["switch.missing_valve"]}
        )
        assert refused["errors"], refused
        done = await configure(
            form["flow_id"], {**wide, "more_valves": ["switch.test_valve_2"]}
        )
        assert done["type"] == "create_entry", done
        await hass.async_block_till_done()
        (room,) = entry.options["profile"]["rooms"].values()
        assert room["more_valves"] == ["switch.test_valve_2"] and room["driver"], room
        assert (
            entry.options["active"] is True and entry.state == ConfigEntryState.LOADED
        )
        manager = entry.runtime_data.lanes[0].plant.components["fbh_manager"]
        assert manager.members["switch.test_valve"] == [
            "switch.test_valve",
            "switch.test_valve_2",
        ], manager.members
        form = await open_step(*room_steps, "room")
        shown = suggested(form["data_schema"])
        assert shown["more_valves"] == ["switch.test_valve_2"], shown
        # Emptying the field makes it a room with one valve again.
        done = await configure(form["flow_id"], wide)
        assert done["type"] == "create_entry", done
        await hass.async_block_till_done()
        (room,) = entry.options["profile"]["rooms"].values()
        assert "more_valves" not in room and entry.options["active"], room
        # An old thermostat switching the valve again refuses such a change.
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": "climate.thermostat_ki_test", "hvac_mode": "heat"},
            blocking=True,
        )
        form = await open_step(*room_steps, "room")
        refused = await configure(form["flow_id"], values)
        assert refused["errors"] == {"base": "active_conflict"}, refused
        assert (
            "climate.thermostat_ki_test"
            in refused["description_placeholders"]["problem"]
        ), refused
        # A rule is no binding and is stored all the same.
        await edit((*room_steps, "comfort"), {"home": 20.5, "advanced": {}})
        assert entry.options["active"] is True
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": "climate.thermostat_ki_test", "hvac_mode": "off"},
            blocking=True,
        )
        await edit(("operation",), {"active": False})
        # Removing a room takes its rules and its device along.
        await edit((*room_steps, "room_remove"), {"confirm": True})
        profile = entry.options["profile"]
        assert profile["rooms"] == {} and list(profile["comfort"]) == [radiator_key]
        devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        assert names(devices) == ["Test house", "Test radiator"], devices
        assert (await hass.config_entries.async_remove(entry.entry_id))[
            "require_restart"
        ] is False
        assert not store.exists(), list(store.iterdir())
        left = [issue for domain, issue in issues.issues if domain == DOMAIN]
        assert not left, left
        assert not warnings.messages, warnings.messages
    finally:
        await hass.async_stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        shutil.copytree(ROOT / "custom_components", folder / "custom_components")
        (folder / "configuration.yaml").write_text(
            "homeassistant:\n  name: Test\n  time_zone: UTC\n  unit_system: metric\n"
            "http:\n  server_host: 127.0.0.1\n"
            # An earlier thermostat that still switches the room valve.
            "climate:\n  - platform: generic_thermostat\n    name: Thermostat KI Test\n"
            "    heater: switch.test_valve\n    target_sensor: sensor.test_room\n"
            "    target_temp: 21.5\n    initial_hvac_mode: heat\n",
            encoding="utf-8",
        )
        asyncio.run(run(folder), loop_factory=runner.create_event_loop)
