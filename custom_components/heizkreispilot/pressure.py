"""FBH-Pumpe: Soll-Förderhöhe der Grundfos ALPHA3 nach geöffneten Stellantrieben.

Regeln (Konzept vom 03.12.2026):
- 0 offene Stellantriebe -> head_min (2,0 m), je offenem +head_per_valve (0,3 m),
  ab 10 offenen head_max (5,0 m).
- Ein Ventil zählt erst als offen, wenn es open_delay (180 s) eingeschaltet ist
  (thermischer Stellantrieb offen): erst dann wird erhöht. Beim AUS-Befehl zählt
  es sofort als zu: es wird gleichzeitig gesenkt.
- Kälter draußen -> etwas höher; Vorlauf über Referenz -> höher, darunter -> niedriger
  (gemeinsam nach oben gedeckelt).
- Nachtabsenkung 21:30-05:00 nur für die Pumpe (-night_offset).
- Nicht zu oft schreiben: Totband 0,3 m (ein Ventil), Mindestabstand (Erhöhen 5 min,
  Senken 2 min), geschrieben wird nur über die HA-Integration (Bluetooth, jede Aktion
  eigene Verbindung).
- Schließt ein Ventil, wird ohne Totband gesenkt, damit kein zu hoher Druck auf den
  restlichen Kreisen liegt (Geräusche). Alle Ventile, die innerhalb der Sammelzeit
  (60 s) schließen, teilen sich einen Schreibvorgang.
- dry_run: true (Phase 1) rechnet und protokolliert nur, schreibt nie an die Pumpe.
- Schaltet die Pumpe nie auf Stopp und ändert nie die Betriebsart.

Läuft mit einer eigenen Warteschlange je Pumpe, weil Bluetooth-Aktionen bis
zu ~85 s dauern können; die Raumregelung wird dadurch nie blockiert.
"""

import json
import math
import os
import time
from datetime import datetime, timedelta

from .engine import Component

BAD = ("unavailable", "unknown", "none", "")


class PressurePump(Component):
    def initialize(self):
        a = self.args
        self.dry_run = bool(a.get("dry_run", True))
        self.label = f"Pumpe {a['name']}" if a.get("name") else "Grundfos ALPHA3"
        self.valves = list(a.get("valves") or [])
        if not self.valves:
            raise ValueError(
                "Keine Ventile konfiguriert (valves oder fbh_manager.all_valves)"
            )
        self.open_delay = int(a.get("open_delay_seconds", 180))
        self.head_min = float(a.get("head_min", 2.0))
        self.head_max = float(a.get("head_max", 5.0))
        self.head_per_valve = float(a.get("head_per_valve", 0.3))
        self.outdoor_temp = a.get("outdoor_temp")
        self.outdoor_ref = float(a.get("outdoor_ref", 5.0))
        self.outdoor_gain = float(a.get("outdoor_gain", 0.02))
        self.flow_temp = a.get("flow_temp")
        self.flow_ref = float(a.get("flow_ref", 36.0))
        self.flow_gain = float(a.get("flow_gain", 0.05))
        self.flow_limit = float(a.get("flow_limit", 0.3))
        self.corr_up_limit = float(a.get("corrections_up_limit", 0.4))
        self.night_start = self._parse_time(a.get("night_start", "21:30"))
        self.night_end = self._parse_time(a.get("night_end", "05:00"))
        self.night_offset = float(a.get("night_offset", 0.3))
        nhm = a.get(
            "night_head_max"
        )  # nachts max. Foerderhoehe (m), None = kein Deckel
        self.night_head_max = float(nhm) if nhm is not None else None
        # A new setpoint is written only this far from the one in force; 0.3 m
        # is one valve. A closing valve lowers without it, see _decide.
        self.deadband = float(a.get("deadband", 0.3))
        # Valves closing within this time share one write. A thermal actuator
        # needs minutes to close, so the head is still down before the valve is.
        self.collect = int(a.get("close_collect_seconds", 60))
        self._closing_since = None
        self.min_up = int(a.get("min_write_interval_up", 300))
        self.min_down = int(a.get("min_write_interval_down", 120))
        self.setpoint_entity = a["setpoint_entity"]
        self.mode_entity = a["mode_entity"]
        self.control_entity = a["control_entity"]
        self.enable_entity = a.get("enable_entity")  # optional input_boolean
        self.measure = a.get("measure_entities", {})
        self.log_file = a["log_file"]
        self.log_max_bytes = int(a.get("log_max_bytes", 30_000_000))
        self.notify_enabled = bool(a.get("notify_enabled", True))
        self.unreachable_alarm = int(a.get("unreachable_alarm_seconds", 1800))
        # Bluetooth drops every few minutes for ~1 min; a write in such a moment is lost.
        self.verify_timeout = int(a.get("verify_timeout_seconds", 150))
        self.fail_alarm = int(a.get("write_fail_alarm", 5))
        # A valve without feedback pauses the control only this long. After that
        # the head follows the valves that still report, so one dead actuator
        # cannot pin the pump to an old setpoint for days.
        self.uncertain_hold = int(a.get("uncertain_hold_seconds", 600))
        self._uncertain_since = None
        self.fail_backoff = int(a.get("write_fail_backoff_seconds", 900))

        now = time.time()
        self._on_since = {}
        for v in self.valves:
            raw = self.get_state(v, attribute="all") or {}
            if str(raw.get("state", "")).lower() == "on":
                self._on_since[v] = self._ts(raw.get("last_changed"), now)
            self.listen_state(self._valve_changed, v)
        self._current = None  # last setpoint written (or simulated in dry_run)
        self._last_write = 0.0
        self._verify = None  # (target, written_at, attempts)
        self._failures = 0
        self._fail_cycles = 0
        self._backoff_until = 0.0
        self._unreachable_since = None
        self._paused_reason = None
        self._last_target = None
        self._writes = []  # timestamps for the hourly statistics
        self._eval_handle = None
        # "?" = unknown after a start: an alarm raised before it stays until the
        # pump shows that its cause is gone.
        self._notified = {key: "?" for key in ("unreachable", "write")}
        self.run_every(self._tick, self.datetime() + timedelta(seconds=10), 60)
        self.log(
            f"[FBH-PUMPE] gestartet ({'Beobachtung, schreibt nichts' if self.dry_run else 'aktiv'}) | "
            f"{len(self.valves)} Ventile | {self.head_min:.1f}-{self.head_max:.1f} m, "
            f"+{self.head_per_valve:.2f} m/Ventil | Nacht {a.get('night_start', '21:30')}-{a.get('night_end', '05:00')} "
            f"-{self.night_offset:.1f} m"
        )

    # ---------- helpers ----------
    @staticmethod
    def _parse_time(text):
        h, m = str(text).split(":")[:2]
        return int(h) * 60 + int(m)

    @staticmethod
    def _ts(raw, fallback):
        try:
            return min(
                time.time(),
                datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp(),
            )
        except (TypeError, ValueError):
            return fallback

    def _num(self, entity):
        try:
            v = float(self.get_state(entity))
            return v if math.isfinite(v) else None
        except (TypeError, ValueError):
            return None

    def _state(self, entity):
        return str(self.get_state(entity)).strip().lower()

    def _night(self):
        t = self.datetime()
        m = t.hour * 60 + t.minute
        if self.night_start <= self.night_end:
            return self.night_start <= m < self.night_end
        return m >= self.night_start or m < self.night_end

    def _notify(self, key, message):
        if not self.notify_enabled or self._notified.get(key) == message:
            return
        nid = f"fbh_pumpe_{key}"
        try:
            if message is None:
                self.call_service(
                    "persistent_notification/dismiss", notification_id=nid
                )
            else:
                self.call_service(
                    "persistent_notification/create",
                    title="FBH Pumpe",
                    message=message,
                    notification_id=nid,
                )
            self._notified[key] = message
        except Exception as exc:
            self.log(f"[FBH-PUMPE] notification failed: {exc}", level="WARNING")

    # ---------- valve tracking ----------
    def _valve_changed(self, entity, attribute, old, new, kwargs):
        now = time.time()
        if str(new).lower() == "on":
            self._on_since.setdefault(entity, now)
            # raise only once the thermal actuator is open
            self.run_in(self._tick, self.open_delay + 2)
        else:
            self._on_since.pop(entity, None)
            # Lower while the valve closes, once for all that close together.
            if self._closing_since is None:
                self._closing_since = now
            if self._eval_handle is None:
                self._eval_handle = self.run_in(
                    self._tick_after_close, self.collect + 1
                )

    def _tick_after_close(self, kwargs):
        self._eval_handle = None
        self._tick(kwargs)

    def _resync_valves(self, now):
        for v in self.valves:
            raw = self.get_state(v, attribute="all") or {}
            on = str(raw.get("state", "")).lower() == "on"
            if on and v not in self._on_since:
                self._on_since[v] = self._ts(raw.get("last_changed"), now)
            elif not on and v in self._on_since:
                self._on_since.pop(v, None)
                if self._closing_since is None:
                    self._closing_since = now

    # ---------- control ----------
    def target_head(self, now):
        n_on = len(self._on_since)
        n_open = sum(1 for t in self._on_since.values() if now - t >= self.open_delay)
        base = min(self.head_max, self.head_min + self.head_per_valve * n_open)
        tout, tflow = self._num(self.outdoor_temp), self._num(self.flow_temp)
        c_out = (
            self.outdoor_gain * max(0.0, min(20.0, self.outdoor_ref - tout))
            if tout is not None
            else 0.0
        )
        c_flow = (
            max(
                -self.flow_limit,
                min(self.flow_limit, self.flow_gain * (tflow - self.flow_ref)),
            )
            if tflow is not None
            else 0.0
        )
        corr = min(self.corr_up_limit, c_out + c_flow)
        night = self._night()
        if night:
            corr -= self.night_offset
        target = round(max(self.head_min, min(self.head_max, base + corr)), 1)
        cap = self.night_head_max if night else None
        if cap is not None:
            target = min(target, round(cap, 1))
        return dict(
            target=target,
            base=round(base, 2),
            n_on=n_on,
            n_open=n_open,
            tout=tout,
            tflow=tflow,
            c_out=round(c_out, 2),
            c_flow=round(c_flow, 2),
            night=night,
            cap=cap,
        )

    def _pump_state(self):
        sp = self._num(self.setpoint_entity)
        meas = {k: self._num(e) for k, e in self.measure.items()}
        return dict(
            setpoint=sp,
            mode=self.get_state(self.mode_entity),
            control=self.get_state(self.control_entity),
            available=self._state(self.mode_entity) not in BAD,
            **meas,
        )

    def _tick(self, kwargs):
        now = time.time()
        self._resync_valves(now)
        d = self.target_head(now)
        pump = self._pump_state()
        silent = [v for v in self.valves if self._state(v) not in ("on", "off")]
        if not silent:
            self._uncertain_since = None
        elif self._uncertain_since is None:
            self._uncertain_since = now
        if silent and now - self._uncertain_since < self.uncertain_hold:
            decision = "wartet auf Ventilrückmeldung"
        else:
            decision = self._decide(now, d["target"], pump, d.get("cap"))
            if silent:
                decision += f" (ohne {len(silent)} Ventil(e) ohne Rückmeldung)"
        self.summary = dict(decision=decision, feedback=pump, n_silent=len(silent), **d)
        self._write_log(now, d, pump, decision)
        if d["target"] != self._last_target:
            self.log(
                f"[FBH-PUMPE] Soll {d['target']:.1f} m ({d['n_open']} offen/{d['n_on']} an, "
                f"außen {d['tout']}, VL {d['tflow']}, {'Nacht' if d['night'] else 'Tag'}) -> {decision}"
            )
            self._last_target = d["target"]

    def _decide(self, now, target, pump, cap=None):
        # reachability (alarm only; reading continues)
        if not pump["available"]:
            self._unreachable_since = self._unreachable_since or now
            if now - self._unreachable_since >= self.unreachable_alarm:
                self._notify(
                    "unreachable",
                    f"{self.label} ist seit über 30 min nicht erreichbar (Bluetooth). "
                    "Die Pumpe läuft mit ihrem letzten Sollwert weiter.",
                )
            return "Pumpe nicht erreichbar"
        self._unreachable_since = None
        self._notify("unreachable", None)
        if self._current is None:
            self._current = pump["setpoint"] if pump["setpoint"] is not None else None
        # confirm a previous write by reading the pump's setpoint back
        if self._verify and not self.dry_run:
            want, at, tries = self._verify
            if pump["setpoint"] is not None and abs(pump["setpoint"] - want) <= 0.05:
                self._verify, self._failures, self._fail_cycles = None, 0, 0
                self._notify("write", None)
            elif now - at > self.verify_timeout:
                self._verify = None
                self._failures += 1
                self._current = pump["setpoint"]
                if self._failures >= self.fail_alarm:
                    # doubles per unsuccessful cycle (15, 30, 60, 120 min) so a pump that
                    # never accepts commands is not hammered over Bluetooth
                    pause = min(7200, self.fail_backoff * 2**self._fail_cycles)
                    self._fail_cycles += 1
                    self._backoff_until = now + pause
                    self._failures = 0
                    self._notify(
                        "write",
                        f"Sollwert {want:.1f} m konnte {self.fail_alarm}x nicht an {self.label} übertragen werden "
                        f"(Bluetooth). Nächster Versuch in {pause // 60} min.",
                    )
        if not self.dry_run and self._verify is None and pump["setpoint"] is not None:
            self._current = pump["setpoint"]
        reason = self._pause_reason(pump)
        if reason:
            if reason != self._paused_reason:
                self.log(f"[FBH-PUMPE] pausiert: {reason}")
            self._paused_reason = reason
            return f"pausiert ({reason})"
        self._paused_reason = None
        cur = self._current
        if self._closing_since is not None:
            if cur is None or target > cur - 0.05:
                self._closing_since = None  # nothing to lower
            else:
                # A valve closed: the remaining circuits must not get its share
                # of the head. No deadband, only the time to collect the others.
                if (
                    now - self._closing_since < self.collect
                    or now - self._last_write < self.collect
                    or now < self._backoff_until
                    or self._verify
                ):
                    return f"wartet ({target:.1f} m)"
                self._closing_since = None
                return self._write(now, target)
        over_cap = (
            cap is not None and cur is not None and cur > cap + 0.05
        )  # nachts ueber Deckel: Totband ignorieren
        if (
            cur is not None
            and abs(target - cur) < self.deadband - 1e-9
            and not over_cap
        ):
            if self._notified.get("write") == "?" and not self.dry_run:
                self._notify("write", None)  # the pump holds the wanted setpoint
            return f"bleibt {cur:.1f} m"
        wait = self.min_down if (cur is not None and target < cur) else self.min_up
        if now - self._last_write < wait or now < self._backoff_until or self._verify:
            return f"wartet ({target:.1f} m)"
        return self._write(now, target)

    def _pause_reason(self, pump):
        if self.enable_entity and self._state(self.enable_entity) == "off":
            return "Pumpenregelung in HA ausgeschaltet"
        if self._state(self.control_entity) != self.args["control_value"].lower():
            return "Regelungsart nicht freigegeben"
        if self._state(self.mode_entity) != self.args["mode_value"].lower():
            return f"Betriebsart {pump['mode']} (manuell)"
        if pump["setpoint"] is None:
            return "Soll-Förderhöhe nicht verfügbar (Regelungsart in Grundfos GO auf Konstantdruck stellen)"
        return None

    def _write(self, now, target):
        self._last_write = now
        self._writes.append(now)
        self._writes = [t for t in self._writes if now - t <= 3600]
        if self.dry_run:
            self._current = target
            return f"würde schreiben {target:.1f} m ({len(self._writes)}/h)"
        try:
            self.call_service(
                "number/set_value", entity_id=self.setpoint_entity, value=target
            )
        except Exception as exc:
            self._failures += 1
            if self._failures >= self.fail_alarm:
                self._backoff_until = now + min(
                    7200, self.fail_backoff * 2 ** min(8, self._fail_cycles)
                )
                self._fail_cycles += 1
                self._failures = 0
            self.log(f"[FBH-PUMPE] schreiben fehlgeschlagen: {exc}", level="WARNING")
            return f"Fehler ({exc})"
        self._current = target
        self._verify = (target, now, 1)
        self.log(
            f"[FBH-PUMPE] Soll-Förderhöhe {target:.1f} m geschrieben ({len(self._writes)}/h)"
        )
        return f"geschrieben {target:.1f} m"

    def _write_log(self, now, d, pump, decision):
        try:
            if (
                os.path.exists(self.log_file)
                and os.path.getsize(self.log_file) > self.log_max_bytes
            ):
                os.replace(self.log_file, self.log_file + ".1")
            rec = dict(
                ts=round(now, 1),
                dry_run=self.dry_run,
                **d,
                current=self._current,
                decision=decision,
                open=sorted(
                    v.split(".")[-1]
                    for v, t in self._on_since.items()
                    if now - t >= self.open_delay
                ),
                pump=pump,
            )
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception as exc:
            self.log(f"[FBH-PUMPE] log write failed: {exc}", level="WARNING")
