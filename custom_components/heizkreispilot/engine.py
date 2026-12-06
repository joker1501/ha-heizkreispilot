"""Serial execution context for the original room and circuit algorithms."""

from collections import defaultdict
from datetime import datetime
import itertools
import logging
import time
from zoneinfo import ZoneInfo

LOG = logging.getLogger(__package__)


class Component:
    def __init__(self, host, name, args):
        self.host, self.name, self.args = host, name, args

    def get_state(self, entity, attribute=None):
        state = self.host.states.get(entity, {})
        if attribute == "all":
            return state
        if attribute is None or attribute == "state":
            return state.get("state")
        return state.get("attributes", {}).get(attribute)

    def get_app(self, name):
        return self.host.components.get(name)

    def datetime(self):
        return datetime.now(self.host.zone)

    def listen_state(self, func, entity, attribute="state"):
        self.host.listeners[entity].append((attribute, func))

    def run_in(self, func, delay):
        return self.host.timer(func, delay)

    def run_every(self, func, start, interval):
        return self.host.timer(func, max(0, start.timestamp() - time.time()), interval)

    def cancel_timer(self, handle):
        self.host.timers.pop(handle, None)

    def call_service(self, service, **data):
        if not self.host.active:
            raise RuntimeError("Observation mode")
        return self.host.service(service, data)

    def log(self, message, level="INFO"):
        LOG.log(getattr(logging, level), "%s", message)


class Engine:
    def __init__(self, active, timezone, service):
        self.active = active
        self.service = service
        self.zone = ZoneInfo(timezone)
        self.states = {}
        self.drivers = {}
        self.components = {}
        self.listeners = defaultdict(list)
        self.timers = {}
        self.ids = itertools.count(1)

    def add(self, cls, key, args):
        item = cls(self, key, args)
        self.components[key] = item
        item.initialize()
        return item

    def timer(self, func, delay, interval=0):
        handle = next(self.ids)
        self.timers[handle] = (time.monotonic() + max(0, delay), interval, func)
        return handle

    def update(self, snapshot):
        previous = self.states
        self.states = snapshot
        for key, listeners in self.listeners.items():
            old, new = previous.get(key, {}), snapshot.get(key, {})
            if old == new:
                continue
            for attr, func in listeners:
                a, b = (
                    (old.get("state"), new.get("state"))
                    if attr == "state"
                    else (
                        old.get("attributes", {}).get(attr),
                        new.get("attributes", {}).get(attr),
                    )
                )
                if a != b:
                    func(key, attr, a, b, {})
        now = time.monotonic()
        for handle, (due, interval, func) in sorted(
            self.timers.copy().items(), key=lambda x: x[1][0]
        ):
            if due > now or handle not in self.timers:
                continue
            if interval:
                self.timers[handle] = (
                    due + (1 + int((now - due) // interval)) * interval,
                    interval,
                    func,
                )
            else:
                del self.timers[handle]
            try:
                func({})
            except Exception:
                LOG.exception("Error running %s", func)

    def close(self):
        for component in reversed(list(self.components.values())):
            if terminate := getattr(component, "terminate", None):
                terminate()
        self.timers.clear()
        self.listeners.clear()
