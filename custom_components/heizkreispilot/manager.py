"""FBH manager: bounded demand, long HM pulses and confirmed-state interlocks.

Room and manifold callbacks run sequentially in one worker.
ON_TIME is armed before switch/turn_on. Normal stops respect min_on_seconds;
explicit off/fault stops may interrupt it. The hardware timer is the fallback
for Homematic outputs during a controller outage. Switching state is not a flow measurement.

A room may have several valves. They switch together and count as one unit,
named by the room's first valve: the unit is on while any of them is on, off
when all are off, and it takes one place at the manifold per valve.
"""

import json
import math
import os
import time
from datetime import datetime, timedelta

from .engine import Component

# An alarm from before a start that nothing confirms or refutes is dropped after
# this time: a room without heat demand cannot prove its valve.
UNPROVEN_SECONDS = 86400


class Manager(Component):
    def initialize(self):
        self.window_seconds = int(self.args.get("window_minutes", 20)) * 60
        self.parallel = {
            str(k): int(v)
            for k, v in self.args.get("parallel", {"1": 3, "2": 3}).items()
        }
        self.min_on = int(self.args.get("min_on_seconds", 600))
        self.min_off = int(self.args.get("min_off_seconds", 300))
        self.min_effective = int(self.args.get("min_effective_pulse", 480))
        self.max_effective = int(self.args.get("max_effective_request_seconds", 1090))
        self.request_ttl = int(
            self.args.get("request_ttl_seconds", self.window_seconds + 90)
        )
        self.grace = int(self.args.get("watchdog_grace_seconds", 45))
        self.confirm_seconds = int(self.args.get("confirmation_seconds", 45))
        self.off_retry = int(self.args.get("watchdog_rate_limit_seconds", 60))
        self.start_spacing = max(2, int(self.args.get("start_spacing_seconds", 3)))
        if not (
            0 < self.min_on <= self.window_seconds
            and self.min_off > 0
            and self.request_ttl >= self.min_on
        ):
            raise ValueError("Invalid minimum pulse, pause or request lifetime")
        if not self.parallel or any(v < 1 for v in self.parallel.values()):
            raise ValueError("Every heating circuit needs a positive parallel limit")
        self.valve_circuits = {
            v: str(c) for v, c in self.args["valve_circuits"].items()
        }
        if any(c not in self.parallel for c in self.valve_circuits.values()):
            raise ValueError("Unknown circuit in valve_circuits")
        self.all_valves = list(self.args.get("all_valves", self.valve_circuits))
        self.valve_names = dict(self.args.get("valve_names") or {})
        if set(self.all_valves) != set(self.valve_circuits):
            raise ValueError("all_valves and valve_circuits must match")
        self.members = {
            v: list((self.args.get("valve_members") or {}).get(v) or [v])
            for v in self.all_valves
        }
        self.owner = {m: v for v, group in self.members.items() for m in group}
        if any(group[0] != v for v, group in self.members.items()) or len(
            self.owner
        ) != sum(len(group) for group in self.members.values()):
            raise ValueError("Every valve belongs to one room, named by its first")
        if any(
            len(group) > self.parallel[self.valve_circuits[v]]
            for v, group in self.members.items()
        ):
            raise ValueError("A room has more valves than its circuit may open")
        self._raw = {}
        self.on_time_service = str(
            self.args.get("on_time_service", "homematicip_local/switch_set_on_time")
        ).replace(".", "/", 1)
        self.service_entity_key = self.args.get("service_entity_key", "entity_id")
        self.service_time_key = self.args.get("service_time_key", "on_time")
        self.delay_file = self.args["delay_file"]
        self.open_delay_default = int(self.args.get("open_delay_default", 180))
        self.open_delay_factor = max(
            0.0, min(1.0, float(self.args.get("open_delay_factor", 0.60)))
        )
        self.starvation_bonus = float(self.args.get("starvation_bonus", 0.25))
        self._delay_map = {}
        self._delay_loaded = 0
        self.requests = {}
        self._needs = {}
        self.active = {c: {} for c in self.parallel}
        self._state = {}
        self._changed = {}
        self._last_off_command = {}
        self._last_start_window = {}
        self._next_start = 0
        self._wake_handle = None
        self._stopping = False
        self.invalid_warn = int(self.args.get("invalid_state_warning_seconds", 600))
        self._invalid_since = {}
        self.notify_enabled = bool(self.args.get("notify_enabled", True))
        self.notify_service = self.args.get("notify_service")
        self.notify_repeat = int(float(self.args.get("notify_repeat_hours", 6)) * 3600)
        self.stuck_alarm = int(self.args.get("stuck_on_alarm_seconds", 300))
        self.state_file = str(self.args["state_file"])
        self.max_continuous_on = int(self.args.get("max_continuous_on_seconds", 10800))
        self._on_fail = {}
        self._switched = set()  # valves that confirmed a start since this start
        self._init_at = time.time()
        self._notify_at = {}
        self._fmt_cache = {}
        # "?" = unknown after a reload: re-created or (after 15 min) dismissed.
        self._notified = {f"fbh_{self._valve_key(m)}": "?" for m in self.owner}
        now = time.time()
        saved = self._load_pulses(now)
        window = int(now // self.window_seconds)
        for valve, w in (saved.get("last_start_window") or {}).items():
            if valve in self.valve_circuits and w == window:
                self._last_start_window[valve] = w
        for valve in self.all_valves:
            self._state[valve], self._changed[valve] = self._read_unit(valve, now)
            for member in self.members[valve]:
                self.listen_state(self._on_valve_state, member)
            if self._state[valve] == "on":
                self._adopt_running(valve, now, (saved.get("active") or {}).get(valve))
        self.run_every(self._dispatch, self.datetime() + timedelta(seconds=5), 30)
        self.log(
            f"[FBH-MGR] min ON={self.min_on}s OFF={self.min_off}s; parallel={self.parallel}; ON_TIME fallback active"
        )

    def _unit_state(self, valve):
        """On while any valve of the room is on, off when all of them are."""
        states = [self._raw.get(m, "unknown") for m in self.members[valve]]
        if "on" in states:
            return "on"
        return next((s for s in states if s != "off"), "off")

    def _read_unit(self, valve, now):
        """State of a room's valves from the snapshot and since when it holds:
        on since the first valve opened, off since the last one closed."""
        stamps = {}
        for member in self.members[valve]:
            raw = self.get_state(member, attribute="all")
            if not isinstance(raw, dict) or raw.get("state") is None:
                self._raw.setdefault(member, "unknown")
                continue
            self._raw[member] = str(raw["state"]).lower()
            stamps[member] = self._timestamp(raw.get("last_changed"), now)
        state = self._unit_state(valve)
        if state == "on":
            opened = [t for m, t in stamps.items() if self._raw[m] == "on"]
            return state, min(opened, default=now)
        return state, max(stamps.values(), default=now)

    def _weight(self, valve):
        return len(self.members[valve])

    def _used(self, circuit):
        """Places of a manifold taken by running rooms."""
        return sum(self._weight(v) for v in self.active[circuit])

    @staticmethod
    def _timestamp(raw, now):
        try:
            return min(
                now, datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
            )
        except (ValueError, TypeError):
            return now

    def _adopt_unmanaged(self, valve, now):
        c = self.valve_circuits[valve]
        self.active[c][valve] = dict(
            started=self._changed[valve],
            expected_off=max(now, self._changed[valve] + self.min_on),
            confirmed=True,
            cancel=True,
            unmanaged=True,
        )

    def _adopt_running(self, valve, now, entry):
        """Resume a pulse saved by the previous instance (same ON edge, not yet
        expired) instead of cancelling it; anything else is adopted as before."""
        try:
            started, expected_off = (
                float(entry["started"]),
                float(entry["expected_off"]),
            )
            if abs(started - self._changed[valve]) <= 120 and expected_off > now:
                c = self.valve_circuits[valve]
                self.active[c][valve] = dict(
                    started=started,
                    expected_off=expected_off,
                    confirmed=True,
                    cancel=bool(entry.get("cancel")),
                )
                self.log(
                    f"[FBH-MGR] {valve}: running pulse resumed, {expected_off - now:.0f}s left"
                )
                return
        except (KeyError, TypeError, ValueError):
            pass
        self._adopt_unmanaged(valve, now)

    def _load_pulses(self, now):
        try:
            with open(self.state_file, encoding="utf-8") as f:
                data = json.load(f)
            if (
                isinstance(data, dict)
                and 0 <= now - float(data.get("saved_at", 0)) <= 3600
            ):
                return data
        except (OSError, ValueError, TypeError):
            pass
        return {}

    def _save_pulses(self):
        try:
            data = dict(
                saved_at=time.time(),
                last_start_window=self._last_start_window,
                active={
                    v: dict(
                        started=st["started"],
                        expected_off=st["expected_off"],
                        cancel=bool(st.get("cancel")),
                    )
                    for a in self.active.values()
                    for v, st in a.items()
                    if st.get("confirmed")
                },
            )
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.state_file)
        except (OSError, TypeError, ValueError) as exc:
            self.log(f"[FBH-MGR] state save failed: {exc}", level="WARNING")

    @staticmethod
    def _valve_key(valve):
        return "valve_" + valve.split(".", 1)[-1]

    def _fmt(self, ts):
        text = self._fmt_cache.get(ts)
        if text is None:
            try:
                text = (
                    self.datetime() - timedelta(seconds=max(0, time.time() - ts))
                ).strftime("%d.%m. %H:%M")
            except Exception:
                text = "?"
            if len(self._fmt_cache) > 50:
                self._fmt_cache.clear()
            self._fmt_cache[ts] = text
        return text

    def _notify(self, key, message):
        """Create/dismiss an HA persistent notification; active ones are
        re-asserted every notify_repeat (they do not survive an HA restart)."""
        if not self.notify_enabled:
            return
        nid = f"fbh_{key}"
        now = time.time()
        current = self._notified.get(nid)
        if current == message and (
            message is None or now - self._notify_at.get(nid, now) < self.notify_repeat
        ):
            return
        if message is None and current == "?" and now - self._init_at < 900:
            return  # after a reload: give a still-active alarm time to re-assert
        try:
            if message is None:
                self._service("persistent_notification/dismiss", notification_id=nid)
            else:
                self._service(
                    "persistent_notification/create",
                    title="FBH Heizung",
                    message=message,
                    notification_id=nid,
                )
                if self.notify_service and current != message:
                    self._service(
                        str(self.notify_service).replace(".", "/", 1),
                        title="FBH Heizung",
                        message=message,
                    )
            self._notified[nid] = message
            self._notify_at[nid] = now
        except Exception as exc:
            self.log(f"[FBH-MGR] notification failed: {exc}", level="WARNING")

    def _valve_alarms(self, now):
        for valve, room in self.owner.items():
            state = self._raw.get(valve)
            st = self.active[self.valve_circuits[room]].get(room)
            since = self._invalid_since.get(valve)
            msg = None
            name = self.valve_names.get(room)
            actor = (
                f"Heizungsaktor {name} ({valve})" if name else f"Heizungsaktor {valve}"
            )
            if since and since[1]:
                msg = f"{actor} ist seit {self._fmt(since[0])} nicht erreichbar - keine Heizstarts möglich."
            elif (
                st
                and state == "on"
                and st.get("stop_since") is not None
                and now - st["stop_since"] >= self.stuck_alarm
            ):
                msg = f"{actor} schaltet nicht ab (AUS-Befehl seit {self._fmt(st['stop_since'])} ohne Wirkung)."
            elif self._on_fail.get(valve, 0) >= 3:
                msg = f"{actor} schaltet nicht ein (mehrfach keine Bestätigung)."
            key = self._valve_key(valve)
            if (
                msg is None
                and self._notified.get(f"fbh_{key}") == "?"
                and valve not in self._switched
                and now - self._init_at < UNPROVEN_SECONDS
            ):
                # An alarm from before the start: a valve that did not switch
                # shows that it works again only with its next confirmed start.
                continue
            self._notify(key, msg)

    def request_heat(
        self,
        circuit,
        valve_switch,
        effective_seconds,
        priority,
        force_off=False,
        extend=False,
    ):
        if self._stopping or not self.host.active:
            return
        c, valve = str(int(circuit)), valve_switch
        if self.valve_circuits.get(valve) != c:
            raise ValueError(f"Unconfigured valve/circuit: {valve}/{c}")
        eff, priority = float(effective_seconds), float(priority)
        if not math.isfinite(eff) or not math.isfinite(priority):
            raise ValueError("Non-finite heating request")
        eff = max(0, min(self.max_effective, int(eff)))
        now = time.time()
        window = int(now // self.window_seconds)
        old = self.requests.get(valve)
        if force_off or eff == 0:
            self.requests.pop(valve, None)
            st = self.active[c].get(valve)
            if st:
                st["cancel"] = True
            if force_off and (st or self._state.get(valve) == "on"):
                self._stop(valve, now, "explicit off / invalid input / overtemperature")
            self._wake()
            return
        # A request describes one concrete pulse, not energy debt. Replanning an
        # active pulse must never queue or re-arm another one.
        fresh = old and now < old["expires"]
        waiting = old["waiting"] if fresh else now
        self.requests[valve] = dict(
            circuit=c,
            credit=0 if valve in self.active[c] else eff,
            priority=max(0, priority),
            expires=now + self.request_ttl,
            window=window,
            waiting=waiting,
        )
        if extend:
            self._extend(valve, now)
        self._wake()

    def note_need(self, valve, wants, seconds):
        """A room below its setpoint. Its request alone does not show it: a room
        that sees no free place within its window requests nothing."""
        if wants:
            self._needs[valve] = time.time() + seconds
        else:
            self._needs.pop(valve, None)

    def get_heat_status(self, valve):
        """Read-only snapshot for the room planner; actual starts recheck limits."""
        c = self.valve_circuits[valve]
        now = time.time()
        if self._refresh_valve(valve, now):
            self._wake()
        st = self.active[c].get(valve)
        age = max(0, now - st["started"]) if st else 0
        remaining = max(0, st["expected_off"] - now) if st else 0
        min_remaining = max(0, self.min_on - age) if st else 0
        if st and st.get("cancel"):
            remaining = min(remaining, min_remaining)
        available = (
            max(0, self._changed[valve] + self.min_off - now)
            if not st
            else remaining + self.min_off
        )
        last_window = self._last_start_window.get(valve, -1)
        if last_window == int(now // self.window_seconds):
            available = max(available, (last_window + 1) * self.window_seconds - now)
        used = self._used(c)
        if used + self._weight(valve) > self.parallel[c] and not st:
            # This is an estimate, not a promised reservation: fairness and
            # failed OFF acknowledgements may delay allocation further.
            releases = [
                max(0, a["expected_off"] - now) for a in self.active[c].values()
            ]
            available = max(available, min(releases, default=0))
        available = max(available, self._next_start - now, 0)
        # Another room of the manifold waits for places it does not find.
        contended = any(
            self.valve_circuits[v] == c
            and v != valve
            and v not in self.active[c]
            and now < until
            and used + self._weight(v) > self.parallel[c]
            for v, until in self._needs.items()
        )
        return dict(
            state=self._state[valve],
            active=bool(st),
            on_age=age,
            remaining_on=remaining,
            min_on_remaining=min_remaining,
            cancelled=bool(st and st.get("cancel")),
            available_in=available,
            last_start_window=last_window,
            contended=contended,
            window_seconds=self.window_seconds,
            min_on=self.min_on,
            min_off=self.min_off,
            min_effective=self.min_effective,
            max_effective=self.max_effective,
            request_ttl=self.request_ttl,
            open_delay_eff=int(
                round(self._get_open_delay(valve) * self.open_delay_factor)
            ),
            can_extend=bool(
                st
                and st.get("confirmed")
                and not st.get("cancel")
                and not st.get("unmanaged")
                and self._state.get(valve) == "on"
                and now - st["started"] < self.max_continuous_on
            ),
        )

    def _wake(self, delay=2):
        if not self._stopping and self._wake_handle is None:
            self._wake_handle = self.run_in(self._wake_dispatch, max(1, delay))

    def _wake_dispatch(self, kwargs):
        self._wake_handle = None
        self._dispatch(kwargs)

    def _on_valve_state(self, entity, attribute, old, new, kwargs):
        state = str(new).lower()
        if state == self._raw.get(entity):
            return
        self._raw[entity] = state
        valve = self.owner[entity]
        unit = self._unit_state(valve)
        if unit != self._state.get(valve):
            now = time.time()
            self._apply_valve_state(valve, unit, now, now)
        self._wake()

    def _switch_on(self, valve, seconds):
        """Arm the timer of every valve of the room, then switch it on."""
        for member in self.members[valve]:
            self._service(
                self.on_time_service,
                **{self.service_entity_key: member, self.service_time_key: seconds},
            )
            self._service("switch/turn_on", entity_id=member)

    def _note_working(self, valve):
        """A valve that is on after a start works."""
        for member in self.members[valve]:
            if self._raw.get(member) == "on":
                self._on_fail.pop(member, None)
                self._switched.add(member)

    def _extend(self, valve, now):
        """Re-arm the hardware ON_TIME of a running, confirmed pulse to one window
        from now. The 20-min hardware fallback stays intact at all times."""
        st = self.active[self.valve_circuits[valve]].get(valve)
        if (
            not st
            or st.get("cancel")
            or not st.get("confirmed")
            or st.get("unmanaged")
            or self._state.get(valve) != "on"
            or now - st["started"] >= self.max_continuous_on
        ):
            return False
        if now + self.window_seconds > st["started"] + self.max_continuous_on:
            return False
        if st["expected_off"] - now > self.window_seconds - 300:
            return True  # enough ON time left; re-arm at a later tick
        try:
            self._switch_on(valve, self.window_seconds)
        except Exception as exc:
            self.log(f"[FBH-MGR] extend failed {valve}: {exc}", level="WARNING")
            return False
        st["expected_off"] = now + self.window_seconds
        st["extended"] = st.get("extended", 0) + 1
        self.log(
            f"[FBH-MGR] {valve}: pulse extended, ON_TIME re-armed {self.window_seconds}s "
            f"(running {(now - st['started']) / 60:.0f} min, x{st['extended']})"
        )
        return True

    def _apply_valve_state(self, valve, state, changed, now):
        self._state[valve] = state
        self._changed[valve] = changed
        c = self.valve_circuits[valve]
        st = self.active[c].get(valve)
        if state == "on":
            if st:
                if not st["confirmed"]:
                    st["started"] = changed
                st["confirmed"] = True
                self._note_working(valve)
            else:
                self._adopt_unmanaged(valve, now)
        elif state == "off" and st:
            self.active[c].pop(valve, None)

    def _refresh_valve(self, valve, now):
        """Resync with the state snapshot. Callbacks alone can miss a
        transition (e.g. across an HA/CCU reconnect); an OFF valve that is not
        switched would then stay blocked as 'unknown' until its next change."""
        raw = self.get_state(valve, attribute="all")
        if not isinstance(raw, dict) or raw.get("state") is None:
            return False
        state, changed = self._read_unit(valve, now)
        old = self._state.get(valve)
        if state == old:
            return False
        self.log(f"[FBH-MGR] {valve}: state resync {old} -> {state}")
        self._apply_valve_state(valve, state, changed, now)
        return True

    def _check_valve_valid(self, valve, now):
        state = self._raw.get(valve)
        if state in ("on", "off"):
            since = self._invalid_since.pop(valve, None)
            if since and since[1]:
                self.log(
                    f"[FBH-MGR] {valve}: state {state} again after {(now - since[0]) / 60:.0f} min"
                )
            return
        since = self._invalid_since.setdefault(valve, [now, False])
        if not since[1] and now - since[0] >= self.invalid_warn:
            since[1] = True
            self.log(
                f"[FBH-MGR] {valve}: state '{state}' for {(now - since[0]) / 60:.0f} min - no heating starts",
                level="WARNING",
            )

    def _get_open_delay(self, valve):
        now = time.time()
        if now - self._delay_loaded >= 60:
            self._delay_loaded = now
            try:
                with open(self.delay_file, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._delay_map = data
            except (OSError, ValueError):
                pass
        raw = self._delay_map.get(valve, self.open_delay_default)
        if isinstance(raw, dict):
            raw = raw.get("open_delay", self.open_delay_default)
        try:
            return max(30, min(600, int(raw)))
        except (ValueError, TypeError, OverflowError):
            return self.open_delay_default

    def _build_plan(self, eff, od):
        loss = int(round(od * self.open_delay_factor))
        minimum = max(self.min_effective, self.min_on - loss)
        if eff < minimum:
            return []
        on_time = min(self.window_seconds, int(eff) + loss)
        return [dict(on_time=on_time, effective=on_time - loss, off_after=0)]

    def _service(self, service, **data):
        if (
            service == self.on_time_service
            and self.host.drivers.get(data.get("entity_id")) == "switch"
        ):
            return True
        result = self.call_service(service, **data)
        if result is False or (
            isinstance(result, dict)
            and (result.get("success") is False or result.get("error"))
        ):
            raise RuntimeError(f"{service} rejected: {result}")
        return result

    def _check_members(self, valve, st, now):
        """Count a valve that stays off while the others of its room are on."""
        if (
            self._weight(valve) == 1
            or st.get("unmanaged")
            or st.get("stop_since") is not None
            or now - st["started"] < self.confirm_seconds
            # Hardware timers of one room do not end in the same second.
            or now >= st["expected_off"] - self.grace
        ):
            return
        missed = st.setdefault("missed", set())
        for member in self.members[valve]:
            if self._raw.get(member) == "off" and member not in missed:
                missed.add(member)
                self._on_fail[member] = self._on_fail.get(member, 0) + 1
                self.log(f"[FBH-MGR] ON not confirmed: {member}", level="WARNING")

    def _stop(self, valve, now, reason):
        st = self.active[self.valve_circuits[valve]].get(valve)
        if st is not None:
            st.setdefault("stop_since", now)
        if now - self._last_off_command.get(valve, -1e20) < self.off_retry:
            return
        self._last_off_command[valve] = now
        for member in self.members[valve]:
            try:
                self._service("switch/turn_off", entity_id=member)
                self.log(f"[FBH-MGR] OFF {member}: {reason}")
            except Exception as exc:
                self.log(f"[FBH-MGR] OFF failed {member}: {exc}", level="ERROR")
        # Keep reserving capacity until an OFF state is received.

    def _dispatch(self, kwargs):
        if self._stopping or not self.host.active:
            return
        now = time.time()
        window = int(now // self.window_seconds)
        for valve in self.all_valves:
            self._refresh_valve(valve, now)
            for member in self.members[valve]:
                self._check_valve_valid(member, now)
        for valve, req in list(self.requests.items()):
            if now >= req["expires"]:
                self.requests.pop(valve, None)
                st = self.active[req["circuit"]].get(valve)
                if st:
                    st["cancel"] = True
        for c, active in self.active.items():
            for valve, st in list(active.items()):
                state = self._state.get(valve)
                if state == "on":
                    st["confirmed"] = True
                    self._note_working(valve)
                    self._check_members(valve, st, now)
                # Initial cached OFF must not release a just-issued ON reservation.
                if state == "off" and (
                    st["confirmed"] or now - st["started"] >= self.confirm_seconds
                ):
                    if not st["confirmed"]:
                        for member in self.members[valve]:
                            self._on_fail[member] = self._on_fail.get(member, 0) + 1
                        self.log(
                            f"[FBH-MGR] ON not confirmed: {valve}", level="WARNING"
                        )
                        self._stop(valve, now, "ON not confirmed")
                    active.pop(valve, None)
                    self._changed[valve] = max(
                        self._changed[valve], now if not st["confirmed"] else 0
                    )
                    continue
                if st.get("cancel") and now >= st["started"] + self.min_on:
                    self._stop(valve, now, "demand cancelled after minimum ON")
                elif (
                    self.host.drivers.get(valve) == "switch"
                    and now >= st["expected_off"]
                ):
                    self._stop(valve, now, "scheduled end of software pulse")
                elif now >= st["expected_off"] + self.grace:
                    self._stop(
                        valve, now, "ON_TIME exceeded / missing OFF confirmation"
                    )
        self._valve_alarms(now)
        candidates = []
        held = {}  # per manifold: the best room that only lacks places
        for valve, req in self.requests.items():
            c = req["circuit"]
            # Wait for the room's new-window calculation before starting again.
            # Otherwise a manager callback could replay the previous demand just
            # before the thermostat submits OFF at the same window boundary.
            if req["window"] != window:
                continue
            if valve in self.active[c] or self._state.get(valve) != "off":
                continue
            if self._last_start_window.get(valve) == window:
                continue
            if now < self._changed[valve] + self.min_off:
                continue
            # A valve without a known state may be open and keeps its place.
            uncertain = sum(
                1
                for member, v in self.owner.items()
                if self.valve_circuits[v] == c
                and self._raw.get(member) not in ("on", "off")
                and v not in self.active[c]
            )
            fits = self._used(c) + uncertain + self._weight(valve) <= self.parallel[c]
            if not fits and self._weight(valve) == 1:
                continue
            plan = self._build_plan(req["credit"], self._get_open_delay(valve))
            if not plan:
                continue
            # A queued request must remain valid for a complete minimum pulse.
            available = int(req["expires"] - now)
            if available < self.min_on:
                continue
            block = plan[0]
            if block["on_time"] > available:
                loss = block["on_time"] - block["effective"]
                block = dict(on_time=available, effective=available - loss, off_after=0)
                if block["effective"] < self.min_effective:
                    continue
            age_windows = max(0, (now - req["waiting"]) / self.window_seconds - 1)
            score = req["priority"] + self.starvation_bonus * age_windows
            if fits:
                candidates.append((score, -req["waiting"], valve, block))
            elif now - req["waiting"] >= self.window_seconds:
                held[c] = max(held.get(c, score), score)
        # A room with several valves needs that many free places at once.
        # After a window of waiting, rooms of its manifold that rank lower
        # stop taking the places that come free, so it is not starved.
        candidates = [
            x
            for x in candidates
            if x[0] > held.get(self.requests[x[2]]["circuit"], float("-inf"))
        ]
        if not candidates:
            return
        if now < self._next_start:
            self._wake(math.ceil(self._next_start - now))
            return
        _, _, valve, block = max(candidates)
        req = self.requests[valve]
        c = req["circuit"]
        self.active[c][valve] = dict(
            started=now,
            expected_off=now + block["on_time"],
            confirmed=False,
            cancel=False,
        )
        self._last_start_window[valve] = window
        self._next_start = now + self.start_spacing
        req["credit"] = max(0, req["credit"] - block["effective"])
        req["waiting"] = now
        try:
            self._switch_on(valve, block["on_time"])
            self.log(
                f"[FBH-MGR] {valve}: ON {block['on_time']}s, estimated effective {block['effective']}s; circuit {c} {self._used(c)}/{self.parallel[c]}"
            )
        except Exception as exc:
            self.log(f"[FBH-MGR] start failed {valve}: {exc}", level="ERROR")
            self.active[c][valve]["cancel"] = True
            self._stop(valve, now, "start service failed")
        self._wake(self.start_spacing)

    def terminate(self):
        # Do not restart or chop running HM pulses on an app reload: the next
        # instance resumes them from the state file.
        self._stopping = True
        self._save_pulses()
