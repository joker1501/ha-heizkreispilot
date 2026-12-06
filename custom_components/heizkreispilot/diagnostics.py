"""Diagnostics download: profile, live decisions and the learned room models."""

import json

from homeassistant.components.diagnostics import async_redact_data

from .plant import room_store

# Person entity IDs usually contain first names.
TO_REDACT = {"people"}


def read_models(root, rooms):
    models = {}
    for key, room in rooms.items():
        path = room_store(root, key, room) / "model.json"
        try:
            models[key] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            models[key] = None
    return models


async def async_get_config_entry_diagnostics(hass, entry):
    runtime = entry.runtime_data
    models = await hass.async_add_executor_job(
        read_models, runtime.root, runtime.profile["rooms"]
    )
    return {
        "active": runtime.active,
        "profile": async_redact_data(runtime.profile, TO_REDACT),
        "reports": runtime.reports,
        "models": models,
    }
