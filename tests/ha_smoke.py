"""Boot an isolated HA and exercise the real setup, options and climate platforms."""

import asyncio
from pathlib import Path
import shutil
import tempfile

from homeassistant import bootstrap, runner
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "heizkreispilot"


async def run(folder):
    hass = await bootstrap.async_setup_hass(
        runner.RuntimeConfig(config_dir=str(folder), skip_pip=True)
    )
    assert hass is not None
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
        assert await hass.config_entries.async_unload(entry.entry_id)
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
