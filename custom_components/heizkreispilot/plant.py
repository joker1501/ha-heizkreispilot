"""Build the native controller from an installation profile."""

import hashlib
import json
from pathlib import Path
import time

from .engine import Component, Engine
from .layout import valves_for
from .manager import Manager
from .pressure import PressurePump
from .thermostat import Room


def room_store(root, key, room):
    binding = (room["sensor"], room["valve"], room.get("source", ""))
    digest = hashlib.sha256("|".join(binding).encode()).hexdigest()[:12]
    return root / "rooms" / (key + "-" + digest)


class RelayPump(Component):
    def initialize(self):
        self.summary = {}
        self.last_command = ("", 0)
        self.run_every(self._check, self.datetime(), 2)

    def _check(self, kwargs):
        now = time.time()
        opened = 0
        for valve in self.args["valves"]:
            state = self.get_state(valve, "all")
            if (
                state.get("state") == "on"
                and now - PressurePump._ts(state.get("last_changed"), now)
                >= self.args["delay"]
            ):
                opened += 1
        desired = "on" if opened else "off"
        actual = self.get_state(self.args["entity"])
        self.summary = dict(target=desired, n_open=opened, actual=actual)
        if self.host.active and actual in ("on", "off") and actual != desired:
            last, at = self.last_command
            if last != desired or time.monotonic() - at >= 30:
                self.last_command = (desired, time.monotonic())
                self.call_service(
                    "switch/turn_" + desired, entity_id=self.args["entity"]
                )


class Plant(Engine):
    def __init__(self, profile, active, timezone, service, root, pump_key=None):
        super().__init__(active, timezone, service)
        self.profile, self.root, self.pump_key = profile, Path(root), pump_key
        self.rooms = {}
        self.pump = None

    def start(self, snapshot):
        self.states = snapshot
        self.root.mkdir(parents=True, exist_ok=True)
        rooms = self.profile["rooms"]
        common = dict(
            outdoor_temp=self.profile.get("outdoor", ""),
            flow_temp=self.profile.get("flow", ""),
            notify_enabled=self.active,
        )
        if self.pump_key is not None:
            p = self.profile["pumps"][self.pump_key]
            valves = valves_for(self.profile, p)
            args = {**common, **p, "valves": valves}
            if p["kind"] == "relay":
                self.pump = self.add(RelayPump, self.pump_key, args)
            elif valves:
                args.update(
                    dry_run=not self.active,
                    setpoint_entity=p["entity"],
                    mode_entity=p["mode"],
                    control_entity=p["control"],
                    open_delay_seconds=p["delay"],
                    log_file=str(self.root / ("pump-" + self.pump_key + ".jsonl")),
                )
                args["measure_entities"] = {
                    f: p["measured_" + f]
                    for f in ("flow", "head", "power", "rpm")
                    if p.get("measured_" + f)
                }
                self.pump = self.add(PressurePump, self.pump_key, args)
            return
        if not rooms:
            return
        binding = {r["valve"]: r["circuit"] for r in rooms.values()}
        self.drivers = {r["valve"]: r["driver"] for r in rooms.values()}
        parallel = {k: int(c["limit"]) for k, c in self.profile["circuits"].items()}
        delay_path = self.root / "delays.json"
        delay_path.write_text(
            json.dumps({r["valve"]: r["delay"] for r in rooms.values()}),
            encoding="utf-8",
        )
        self.add(
            Manager,
            "fbh_manager",
            dict(
                valve_circuits=binding,
                valve_names={r["valve"]: r["name"] for r in rooms.values()},
                parallel=parallel,
                notify_enabled=self.active,
                delay_file=str(delay_path),
                state_file=str(
                    self.root
                    / ("pulses.json" if self.active else "observation-pulses.json")
                ),
            ),
        )
        for key, r in rooms.items():
            folder = room_store(self.root, key, r)
            folder.mkdir(parents=True, exist_ok=True)
            model_path = folder / "model.json"
            if "model" in r and not model_path.exists():
                # Import verified coefficients only. Residual heat and sensor age refer to the old run.
                seed = dict(r["model"], version=1, validated=True)
                tmp = folder / "seed.tmp"
                tmp.write_text(
                    json.dumps({"schema_version": 2, "thermal_predictor": seed}),
                    encoding="utf-8",
                )
                tmp.replace(model_path)
            args = dict(
                **common,
                circuit=int(r["circuit"]),
                room_name=r["name"],
                room_temp=r["sensor"],
                valve_switch=r["valve"],
                climate_entity=r.get("source") or "local." + key,
                open_delay_initial=r["delay"],
                band=r.get("band", 0.25),
                max_duty=r.get("max_duty", 0.9),
                pulse_extension=r.get("extend", False),
                delay_file=str(delay_path),
                history_file=str(folder / "history.jsonl"),
                model_file=str(folder / "model.json"),
            )
            self.rooms[key] = self.add(Room, "fbh_ki_" + key, args)

    def report(self):
        if self.pump_key is not None:
            return {"pump_" + self.pump_key: getattr(self.pump, "summary", {})}
        result = {}
        for key, r in self.rooms.items():
            req = getattr(r, "last_request", None)
            p = r._prediction or {}
            decision = "starting"
            if r._last_reason:
                decision = (
                    "fallback"
                    if r._fb
                    and time.time() - r._fb["start"] <= r.fallback_max_hours * 3600
                    and r._last_reason.startswith("Room temperature")
                    and req
                    and not req[1]
                    else "paused"
                )
            elif req:
                decision = (
                    "stop"
                    if req[1]
                    else "extend"
                    if req[2]
                    else "hold"
                    if req[0] == 1
                    else "heat"
                    if req[0] > 0
                    else "wait"
                )
            result["room_" + key] = dict(
                decision=decision,
                reason=r._last_reason,
                requested_seconds=req[0] if req and req[0] > 2 else 0,
                predicted_min=round(p["predicted_min"], 2)
                if "predicted_min" in p
                else None,
                predicted_max=round(p["predicted_max"], 2)
                if "predicted_max" in p
                else None,
                model_validated=r._thermal.validated,
                wait_seconds=p.get("allocation_wait_seconds"),
                valve_feedback=r.get_state(r.valve_switch),
            )
        return result
