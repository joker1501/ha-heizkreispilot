"""State of the whole installation: controlling, and whether anything is wrong."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import callback
from homeassistant.helpers import issue_registry as ir

from .layout import DOMAIN
from .sensor import hub_device


async def async_setup_entry(hass, entry, async_add_entities):
    rt = entry.runtime_data
    async_add_entities([Problem(rt), Active(rt)])


class Hub(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, rt, kind):
        self.rt = rt
        self._attr_translation_key = kind
        self._attr_unique_id = f"{rt.entry.entry_id}_hub_{kind}"
        self._attr_device_info = hub_device(rt.entry)


class Active(Hub):
    """On while HeizkreisPilot switches valves and pumps itself."""

    def __init__(self, rt):
        super().__init__(rt, "active")

    @property
    def is_on(self):
        return self.rt.active


class Problem(Hub):
    """On while a repair issue of the installation is open."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, rt):
        super().__init__(rt, "problem")

    async def async_added_to_hass(self):
        self.async_on_remove(
            self.hass.bus.async_listen(
                ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED, self.changed
            )
        )

    @callback
    def changed(self, event):
        if event.data.get("domain") == DOMAIN:
            self.async_write_ha_state()

    @property
    def open(self):
        return sorted(
            issue_id
            for (domain, issue_id), issue in ir.async_get(self.hass).issues.items()
            if domain == DOMAIN
            # After a restart HA keeps issues that were not raised again as inactive.
            and getattr(issue, "active", True)
            and getattr(issue, "dismissed_version", None) is None
        )

    @property
    def is_on(self):
        return bool(self.open)

    @property
    def extra_state_attributes(self):
        return {"count": len(self.open)}
