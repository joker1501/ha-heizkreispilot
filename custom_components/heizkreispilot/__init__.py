from copy import deepcopy
import logging
from pathlib import Path
import shutil

from homeassistant.components import persistent_notification
from homeassistant.const import Platform
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from . import api
from .layout import DOMAIN
from .runtime import DATA_DIR, Runtime, room_thermostats

PLATFORMS = (Platform.BINARY_SENSOR, Platform.CLIMATE, Platform.SENSOR)
_LOGGER = logging.getLogger(__name__)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass, config):
    await api.setup(hass)
    return True


async def async_migrate_entry(hass, entry):
    if entry.version == 1 and entry.minor_version < 2:
        # Room sensors that report on change only stay quiet for more than an
        # hour, so the former default timeout of the radiator feedback was too short.
        stored = {}
        for place in ("data", "options"):
            stored[place] = deepcopy(dict(getattr(entry, place)))
            rules = stored[place].get("profile", {}).get("comfort", {})
            for rule in rules.values():
                if rule.get("radiator", {}).get("timeout") == 60:
                    rule["radiator"]["timeout"] = 180
        hass.config_entries.async_update_entry(entry, **stored, minor_version=2)
    return entry.version == 1


async def async_setup_entry(hass, entry):
    runtime = entry.runtime_data = Runtime(hass, entry)
    _prune_entities(hass, entry, runtime.profile)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # After the platforms: profile sensors may have moved to their room's device.
    _prune_devices(hass, entry, runtime.profile)
    try:
        await runtime.start()
    except Exception:
        await runtime.stop()
        await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        raise
    entry.async_on_unload(entry.add_update_listener(_reload))
    # Up to 0.7 alarms were notifications; one left over would never clear.
    for alarm in runtime.alarm_ids(always=True):
        persistent_notification.async_dismiss(
            hass, f"{DOMAIN}_{entry.entry_id}_{alarm.removeprefix('alarm_')}"
        )
    hass.data[api.RUNNING] = entry
    api.publish(hass)
    return True


def _prune_entities(hass, entry, profile):
    """Drop only this entry's entities removed in the installation editor."""
    expected = {
        f"{entry.entry_id}_{kind}_{key}_status"
        for kind, group in (
            ("room", "rooms"),
            ("pump", "pumps"),
            ("comfort", "comfort"),
        )
        for key in profile.get(group, {})
    }
    expected.update(f"{entry.entry_id}_hub_{kind}" for kind in ("problem", "active"))
    if profile.get("setback"):
        expected.add(f"{entry.entry_id}_hub_setback")
    for key, rule in profile.get("comfort", {}).items():
        uid = f"{entry.entry_id}_comfort_{key}"
        expected.add(uid + "_phase")
        if rule.get("boost"):
            expected.add(uid + "_boost_end")
        if rule.get("override_minutes"):
            expected.add(uid + "_override_end")
        if rule.get("radiator"):
            expected.add(uid + "_radiator_target")
    expected.update(
        f"{entry.entry_id}_room_{key}_climate"
        for key, r in profile["rooms"].items()
        if not r.get("source")
    )
    entities = er.async_get(hass)
    for row in er.async_entries_for_config_entry(entities, entry.entry_id):
        if row.platform == DOMAIN and row.unique_id not in expected:
            entities.async_remove(row.entity_id)


def _prune_devices(hass, entry, profile):
    """Drop this entry's devices that no longer carry an entity.

    Removing a device removes its entities, so one that still has any stays."""
    rooms = room_thermostats(hass, entry, profile)
    devices = {f"{entry.entry_id}_room_{key}" for key in profile["rooms"]}
    devices.add(f"{entry.entry_id}_hub")
    devices.update(f"{entry.entry_id}_pump_{key}" for key in profile["pumps"])
    devices.update(
        f"{entry.entry_id}_comfort_{key}"
        for key, rule in profile.get("comfort", {}).items()
        if rule["target"] not in rooms
    )
    entities = er.async_get(hass)
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        owned = {key for domain, key in device.identifiers if domain == DOMAIN}
        if (
            owned
            and not owned.intersection(devices)
            and not er.async_entries_for_device(
                entities, device.id, include_disabled_entities=True
            )
        ):
            # The device belongs to this entry alone.
            registry.async_remove_device(device.id)


async def _reload(hass, entry):
    profile = entry.options.get("profile", entry.data["profile"])
    if entry.runtime_data.adopt(profile, bool(entry.options.get("active", False))):
        # Only values of room rules changed: valves and pumps keep running.
        api.publish(hass)
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    hass.data.pop(api.RUNNING, None)
    api.publish(hass)
    await entry.runtime_data.stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


def _delete_store(base, entry_id):
    if not entry_id.isalnum():
        return
    folder = base / entry_id
    try:
        shutil.rmtree(folder)
    except FileNotFoundError:
        pass
    except OSError as exc:
        _LOGGER.warning("Could not delete %s: %s", folder, exc)
        return
    try:
        base.rmdir()  # only succeeds when no other installation keeps data
    except OSError:
        pass


async def async_remove_entry(hass, entry):
    """Delete learned models, pulse state and logs of a removed installation."""
    base = Path(hass.config.path(DATA_DIR))
    await hass.async_add_executor_job(_delete_store, base, entry.entry_id)
    # Alarms outlast a restart, so nothing else would clear them now.
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
