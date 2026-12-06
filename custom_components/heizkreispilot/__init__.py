import logging
from pathlib import Path
import shutil

from homeassistant.const import Platform
from homeassistant.helpers import device_registry as dr, entity_registry as er
from .layout import DOMAIN
from .runtime import DATA_DIR, Runtime

PLATFORMS = (Platform.CLIMATE, Platform.SENSOR)
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry):
    runtime = entry.runtime_data = Runtime(hass, entry)
    _prune_removed(hass, entry, runtime.profile)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    try:
        await runtime.start()
    except Exception:
        await runtime.stop()
        await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        raise
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


def _prune_removed(hass, entry, profile):
    """Drop only this entry's entities and devices removed in the installation editor."""
    devices = {f"{entry.entry_id}_room_{key}" for key in profile["rooms"]}
    devices.update(f"{entry.entry_id}_pump_{key}" for key in profile["pumps"])
    devices.update(
        f"{entry.entry_id}_comfort_{key}" for key in profile.get("comfort", {})
    )
    expected = {key + "_status" for key in devices}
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
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        owned = {key for domain, key in device.identifiers if domain == DOMAIN}
        if owned and not owned.intersection(devices):
            registry.async_update_device(
                device.id, remove_config_entry_id=entry.entry_id
            )


async def _reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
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
