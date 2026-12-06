"""Boot an isolated HA and exercise the real setup, options and climate platforms."""

import asyncio
import importlib
import json
import logging
from pathlib import Path
import shutil
import tempfile

from homeassistant import bootstrap, runner
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er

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

        async def edit(step, values):
            options = hass.config_entries.options
            flow = await options.async_init(entry.entry_id)
            form = await options.async_configure(
                flow["flow_id"], {"next_step_id": step}
            )
            assert form["step_id"] == step, form
            done = await options.async_configure(flow["flow_id"], values)
            assert done["type"] == "create_entry", done
            await hass.async_block_till_done()
            assert entry.state == ConfigEntryState.LOADED

        await edit("circuit", {"name": "Manifold", "limit": 2})
        await edit(
            "room",
            dict(
                name="Test room",
                circuit="1",
                sensor="sensor.test_room",
                valve="switch.test_valve",
                driver="switch",
                delay=180,
                band=0.25,
                max_duty=0.9,
                extend=False,
            ),
        )
        registry = er.async_get(hass)
        entries = er.async_entries_for_config_entry(registry, entry.entry_id)
        thermostat = next(row.entity_id for row in entries if row.domain == "climate")
        assert hass.states.get(thermostat).state == "off"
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
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        configure = hass.config_entries.options.async_configure
        for step in ("comfort_menu", "comfort_add"):
            flow = await configure(flow["flow_id"], {"next_step_id": step})
        assert flow["step_id"] == "comfort", flow
        result = await configure(
            flow["flow_id"],
            {
                "name": "Test comfort",
                "target": thermostat,
                "home": 22.5,
            },
        )
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        await entry.runtime_data.comfort.update(None)
        reports = list(entry.runtime_data.reports.values())
        assert any(report.get("target_celsius") == 22.5 for report in reports)
        assert hass.states.get(thermostat).attributes["temperature"] == 21
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        for step in ("comfort_menu", "comfort_rules_pick"):
            flow = await configure(flow["flow_id"], {"next_step_id": step})
        comfort_key = next(iter(entry.options["profile"]["comfort"]))
        flow = await configure(flow["flow_id"], {"item": comfort_key})
        assert flow["step_id"] == "comfort_rules", flow
        result = await configure(
            flow["flow_id"],
            {
                "device": "input_boolean.cinema",
                "device_temp": 24.5,
                "boost": "switch.fan",
                "boost_temp": 26,
                "boost_minutes": 30,
                "windows": ["binary_sensor.window"],
                "window_temp": 12,
                "window_minutes": 0,
            },
        )
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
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
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        for step in ("comfort_menu", "comfort_add"):
            flow = await configure(flow["flow_id"], {"next_step_id": step})
        result = await configure(
            flow["flow_id"],
            {
                "name": "Test radiator",
                "target": "climate.test_radiator",
                "home": 21,
            },
        )
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        for step in ("comfort_menu", "comfort_radiator_pick"):
            flow = await configure(flow["flow_id"], {"next_step_id": step})
        radiator_key = next(
            key
            for key, rule in entry.options["profile"]["comfort"].items()
            if rule["target"] == "climate.test_radiator"
        )
        flow = await configure(flow["flow_id"], {"item": radiator_key})
        assert flow["step_id"] == "comfort_radiator", flow
        result = await configure(flow["flow_id"], {"sensor": "sensor.test_room"})
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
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
        diagnostics = importlib.import_module(f"custom_components.{DOMAIN}.diagnostics")
        report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        json.dumps(report)
        assert set(report["models"]) == set(entry.options["profile"]["rooms"])
        assert report["active"] is False and report["reports"]
        store = Path(hass.config.path("heizkreispilot_data"))
        assert (store / entry.entry_id / "delays.json").exists()
        assert (await hass.config_entries.async_remove(entry.entry_id))[
            "require_restart"
        ] is False
        assert not store.exists(), list(store.iterdir())
        assert not warnings.messages, warnings.messages
    finally:
        await hass.async_stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        shutil.copytree(ROOT / "custom_components", folder / "custom_components")
        (folder / "configuration.yaml").write_text(
            "homeassistant:\n  name: Test\n  time_zone: UTC\n  unit_system: metric\nhttp:\n  server_host: 127.0.0.1\n",
            encoding="utf-8",
        )
        asyncio.run(run(folder), loop_factory=runner.create_event_loop)
