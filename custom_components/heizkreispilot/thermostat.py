# FBH: adaptive thermal-mass prediction + HM pulse-aware receding horizon.
# Replan every 5 minutes; actual pulses remain >=10 min ON / >=5 min OFF.
# PI/linear forecast remains an explicitly configurable fallback, disabled here.
import os
import json
import time
import math
from datetime import datetime
from datetime import timedelta
from collections import deque

from .engine import Component


class ThermalPredictor:
    """Small gray-box model + pulse-constrained receding-horizon search.

    f is filtered valve/flow input (stored slab heat), not a measured floor
    temperature. All coefficients are estimates. Only chronological holdout
    improvement may replace the initial/previously validated coefficients.
    """

    TAUS = (0.5, 1.0, 1.5, 2.0, 3.0)  # hours

    def __init__(self, temperature, now, saved=None):
        self.gain, self.loss, self.bias = 0.60, 0.006, 0.0
        self.tau_index = 2
        self.filters = [0.0] * len(self.TAUS)
        self.disturbance = 0.0
        self.validated = False
        self.validation_rmse = None
        self.validation_3h_rmse = None
        self.observations = deque(maxlen=192)
        self.last_fit_count = 0
        self.sample_count = 0
        self.last_fit_at = 0
        self.predicted = float(temperature)
        self.anchor = float(temperature)
        self.last_observed = now
        self.window_start = now
        self.heat_integrals = [0.0] * len(self.TAUS)
        self.loss_integral = 0.0
        self.window_valid = True
        # Free-run forecast since the last real sensor change (freeze detection).
        # It uses the disturbance frozen at that change, so a stuck reading
        # cannot "explain itself" through the adaptive disturbance estimate.
        self.shadow = None
        self.shadow_ref = None
        self.shadow_hours = 0.0
        self.shadow_d0 = 0.0
        self._restore(saved or {}, now)

    def _restore(self, saved, now):
        try:
            if saved.get("version") != 1:
                return
            params = [float(saved[k]) for k in ("gain", "loss", "bias")]
            age = now - float(saved["saved_at"])
            if not all(math.isfinite(v) for v in params) or not 0 <= age <= 7 * 86400:
                return
            g, loss, bias = params
            idx = int(saved["tau_index"])
            if not (
                0.12 <= g <= 2.4
                and 0.001 <= loss <= 0.03
                and abs(bias) <= 0.15
                and 0 <= idx < len(self.TAUS)
            ):
                return
            self.gain, self.loss, self.bias, self.tau_index = g, loss, bias, idx
            self.validated = saved.get("validated") is True
            self.validation_rmse = saved.get("validation_rmse")
            self.validation_3h_rmse = saved.get("validation_3h_rmse")
            self.disturbance = self.bias
            values = saved.get("filters", [])
            if len(values) == len(self.TAUS) and age <= 7200:
                for i, value in enumerate(values):
                    value = float(value)
                    if math.isfinite(value):
                        self.filters[i] = max(0, min(2, value)) * math.exp(
                            -age / (self.TAUS[i] * 3600)
                        )
                # Residual disturbances expire quickly, thermal mass does not.
                d = float(saved.get("disturbance", self.bias))
                if math.isfinite(d):
                    self.disturbance = self.bias + (
                        max(-0.4, min(0.4, d)) - self.bias
                    ) * math.exp(-age / 3600)
            if age <= 7200 and saved.get("shadow") is not None:
                sh, ref = float(saved["shadow"]), float(saved["shadow_ref"])
                if math.isfinite(sh) and math.isfinite(ref) and abs(sh - ref) <= 5:
                    self.shadow, self.shadow_ref = sh, ref
                    self.shadow_hours = float(saved.get("shadow_hours", 0)) + age / 3600
                    self.shadow_d0 = float(saved.get("shadow_d0", self.bias))
            # Coefficients persist; new uninterrupted observations are collected
            # after restart so unobserved actuator activity cannot train the fit.
        except (KeyError, TypeError, ValueError, OverflowError):
            return

    @property
    def tau(self):
        return self.TAUS[self.tau_index]

    @staticmethod
    def flow_factor(flow, room):
        # Reference head 12 K (35 C flow / 23 C room), bounded extrapolation.
        return max(0.0, min(2.0, (flow - room) / 12.0)) if flow is not None else 1.0

    @staticmethod
    def filtered_step(f, source, hours, tau):
        decay = math.exp(-hours / tau)
        integral = source * hours + (f - source) * tau * (1 - decay)
        return source + (f - source) * decay, max(0.0, integral)

    def temperature_step(self, room, integral, outdoor, disturbance, hours):
        outside = room - 20.0 if outdoor is None else outdoor
        mean_heat = self.gain * integral / max(hours, 1e-9) + disturbance
        decay = math.exp(-self.loss * hours)
        return outside + (room - outside) * decay + mean_heat * (1 - decay) / self.loss

    def advance(self, seconds, valve_on, room, outdoor, flow, valid=True):
        if seconds <= 0:
            return
        hours = seconds / 3600
        source = self.flow_factor(flow, room) if valve_on else 0.0
        selected_integral = 0.0
        for i, tau in enumerate(self.TAUS):
            self.filters[i], integral = self.filtered_step(
                self.filters[i], source, hours, tau
            )
            self.heat_integrals[i] += integral
            if i == self.tau_index:
                selected_integral = integral
        self.predicted = self.temperature_step(
            self.predicted, selected_integral, outdoor, self.disturbance, hours
        )
        if self.shadow is not None:
            d = self.bias + (self.shadow_d0 - self.bias) * math.exp(-self.shadow_hours)
            self.shadow = self.temperature_step(
                self.shadow, selected_integral, outdoor, d, hours
            )
            self.shadow_hours += hours
        self.loss_integral += (
            (outdoor - room) if outdoor is not None else -20.0
        ) * hours
        self.window_valid &= bool(
            valid and outdoor is not None and flow is not None and seconds <= 1800
        )

    def start_shadow(self, temperature):
        self.shadow = self.shadow_ref = float(temperature)
        self.shadow_hours = 0.0
        self.shadow_d0 = self.disturbance

    def shadow_deviation(self):
        return 0.0 if self.shadow is None else self.shadow - self.shadow_ref

    def steady_duty(self, target, outdoor, flow):
        """Valve duty that holds `target` in steady state (model estimate)."""
        if outdoor is None:
            return None
        source = self.flow_factor(flow, target)
        if source <= 0.05:
            return None
        return max(
            0.0, (self.loss * (target - outdoor) - self.bias) / (self.gain * source)
        )

    def observe(self, temperature, now, valid=True):
        elapsed = now - self.last_observed
        innovation = temperature - self.predicted
        if valid and elapsed > 0:
            alpha = 1 - math.exp(-min(elapsed, 1200) / 2700)
            self.disturbance = max(
                -0.4,
                min(
                    0.4,
                    self.disturbance + alpha * innovation / max(elapsed / 3600, 1 / 60),
                ),
            )
        self.last_observed = now
        self.predicted = temperature
        self.window_valid &= bool(valid and abs(innovation) <= 0.5)
        if now - self.window_start < 1200:
            return
        duration = (now - self.window_start) / 3600
        delta = temperature - self.anchor
        if self.window_valid and 0.30 <= duration <= 0.40 and abs(delta) <= 0.5:
            self.observations.append(
                dict(
                    heat=list(self.heat_integrals),
                    loss=self.loss_integral,
                    hours=duration,
                    delta=delta,
                    ts=now,
                )
            )
            self.sample_count += 1
        self.window_start = now
        self.anchor = temperature
        self.heat_integrals = [0.0] * len(self.TAUS)
        self.loss_integral = 0.0
        self.window_valid = True
        if (
            self.sample_count - self.last_fit_count >= 6
            and now - self.last_fit_at >= 7200
        ):
            self.last_fit_count, self.last_fit_at = self.sample_count, now
            self.fit()

    @staticmethod
    def solve(matrix, vector):
        a = [list(row) + [value] for row, value in zip(matrix, vector)]
        for col in range(3):
            pivot = max(range(col, 3), key=lambda r: abs(a[r][col]))
            a[col], a[pivot] = a[pivot], a[col]
            if abs(a[col][col]) < 1e-10:
                return None
            divisor = a[col][col]
            a[col] = [x / divisor for x in a[col]]
            for row in range(3):
                if row != col:
                    factor = a[row][col]
                    a[row] = [x - factor * y for x, y in zip(a[row], a[col])]
        return [a[i][3] for i in range(3)]

    def fit(self):
        rows = list(self.observations)
        if len(rows) < 36:
            return False
        # A constant heating input cannot identify a thermal response time.
        levels = [r["heat"][self.tau_index] / r["hours"] for r in rows]
        if max(levels) - min(levels) < 0.25:
            return False
        cut = len(rows) * 2 // 3
        train, holdout = rows[:cut], rows[cut:]

        def errors(idx, params):
            g, loss, bias = params
            residuals = [
                r["delta"] - (g * r["heat"][idx] + loss * r["loss"] + bias * r["hours"])
                for r in holdout
            ]
            one = sum(e * e for e in residuals) / len(residuals)
            # Validate accumulated temperature error, not only individual
            # 20-minute increments. This exposes a small persistent model bias.
            long = [
                sum(residuals[i : i + 9])
                for i in range(len(residuals) - 8)
                if all(
                    abs((b["ts"] - a["ts"]) - b["hours"] * 3600) <= 5
                    for a, b in zip(holdout[i : i + 8], holdout[i + 1 : i + 9])
                )
            ]
            if not long:
                return math.inf, one, math.inf
            multi = sum(e * e for e in long) / len(long)
            return one + multi / 9, one, multi

        previous = (self.gain, self.loss, self.bias)
        previous_error, _, previous_multi = errors(self.tau_index, previous)
        best = None
        for idx in range(len(self.TAUS)):
            prior = (0.60, 0.12, 0.0)  # loss is scaled by 20 for conditioning
            ridge = (0.02, 0.05, 0.20)
            matrix = [[ridge[i] if i == j else 0.0 for j in range(3)] for i in range(3)]
            vector = [ridge[i] * prior[i] for i in range(3)]
            for r in train:
                x = (r["heat"][idx], r["loss"] / 20.0, r["hours"])
                for i in range(3):
                    vector[i] += x[i] * r["delta"]
                    for j in range(3):
                        matrix[i][j] += x[i] * x[j]
            result = self.solve(matrix, vector)
            if result is None:
                continue
            params = (result[0], result[1] / 20.0, result[2])
            g, loss, bias = params
            if not (0.12 <= g <= 2.4 and 0.001 <= loss <= 0.03 and abs(bias) <= 0.15):
                continue
            error, one, multi = errors(idx, params)
            if (
                multi <= 0.20**2
                and multi <= previous_multi
                and (best is None or error < best[0])
            ):
                best = (error, idx, params, one, multi)
        # Time-ordered holdout, meaningful improvement, plausible forecast error.
        if (
            best is None
            or best[0] > 0.15**2
            or best[0] >= previous_error * 0.90
            or previous_error - best[0] < 0.000025
        ):
            return False
        self.validation_rmse = math.sqrt(best[3])
        self.validation_3h_rmse = math.sqrt(best[4])
        self.tau_index = best[1]
        self.gain, self.loss, new_bias = best[2]
        self.disturbance = max(-0.4, min(0.4, self.disturbance + new_bias - self.bias))
        self.bias = new_bias
        self.validated = True
        return True

    def snapshot(self, now):
        return dict(
            version=1,
            saved_at=now,
            gain=self.gain,
            loss=self.loss,
            bias=self.bias,
            tau_index=self.tau_index,
            filters=list(self.filters),
            disturbance=self.disturbance,
            validated=self.validated,
            validation_rmse=self.validation_rmse,
            validation_3h_rmse=self.validation_3h_rmse,
            shadow=self.shadow,
            shadow_ref=self.shadow_ref,
            shadow_hours=self.shadow_hours,
            shadow_d0=self.shadow_d0,
            samples_this_run=len(self.observations),
        )

    def plan(
        self,
        room,
        target,
        outdoor,
        flow,
        now,
        status,
        max_effective,
        horizon_minutes=180,
        stop_first=False,
    ):
        """Beam search over feasible OFF / 10 / 15 / ~20 minute pulses.

        Future actions are predictions only. Only the first action is submitted;
        the manager rechecks real interlocks and the next observation replans.
        """
        window = status["window_seconds"]
        loss_seconds = status["open_delay_eff"]
        minimum = max(status["min_on"], status["min_effective"] + loss_seconds)
        maximum = min(window, max_effective + loss_seconds)
        periods = max(3, min(12, math.ceil(horizon_minutes * 60 / window)))
        first_active = status["active"]
        existing_end = now + status["remaining_on"] if first_active else now
        existing_start = now - status["on_age"] if first_active else now
        # node: cost, T, stored input, ON start/end, ready time, last start id,
        # first command (effective seconds), forecast min/max, trace.
        initial = (
            0.0,
            room,
            self.filters[self.tau_index],
            existing_start,
            existing_end,
            now + status["available_in"],
            status["last_start_window"],
            None,
            room,
            room,
            [],
        )
        beam = [initial]
        for step in range(periods):
            cursor = now + step * window
            expanded = []
            for node in beam:
                cost, T, f, start, end, ready, last_id, first, low, high, trace = node
                choices = []
                if step == 0 and first_active:
                    mandatory = now + status["min_on_remaining"]
                    stop_end = min(end, mandatory)
                    choices.append(
                        (
                            start,
                            stop_end,
                            stop_end + status["min_off"],
                            last_id,
                            0,
                            False,
                        )
                    )
                    if not status["cancelled"] and not stop_first:
                        choices.append(
                            (start, end, end + status["min_off"], last_id, 1, False)
                        )
                        # Extend the running pulse: the manager re-arms the hardware
                        # ON_TIME (never more than one window ahead). No new opening
                        # loss and no forced OFF pause while demand is continuous.
                        if status.get("can_extend") and now + window > end + 300:
                            choices.append(
                                (
                                    start,
                                    now + window,
                                    now + window + status["min_off"],
                                    last_id,
                                    2,
                                    False,
                                )
                            )
                elif end > cursor:
                    choices.append((start, end, ready, last_id, 0, False))
                else:
                    choices.append((start, end, ready, last_id, 0, False))
                    earliest = max(cursor, ready)
                    if int(earliest // window) == last_id:
                        earliest = (last_id + 1) * window
                    if step == 0:
                        earliest = max(earliest, now + status["available_in"])
                    if earliest < cursor + window and not (step == 0 and stop_first):
                        cap = maximum
                        if step == 0:
                            cap = min(cap, status["request_ttl"] - (earliest - now))
                        if cap >= minimum:
                            for duration in sorted({minimum, min(cap, 900), cap}):
                                choices.append(
                                    (
                                        earliest,
                                        earliest + duration,
                                        earliest + duration + status["min_off"],
                                        int(earliest // window),
                                        int(duration - loss_seconds),
                                        True,
                                    )
                                )
                for (
                    on_start,
                    on_end,
                    next_ready,
                    next_id,
                    command,
                    new_start,
                ) in choices:
                    nt, nf, score, lo, hi = T, f, cost, low, high
                    t = cursor
                    while t < cursor + window:
                        boundary = min(t + 300, cursor + window)
                        for point in (on_start, on_start + loss_seconds, on_end):
                            if t < point < boundary:
                                boundary = point
                        hours = (boundary - t) / 3600
                        source = (
                            self.flow_factor(flow, nt)
                            if on_start + loss_seconds <= t < on_end
                            else 0.0
                        )
                        nf, integral = self.filtered_step(nf, source, hours, self.tau)
                        disturbance = self.bias + (
                            self.disturbance - self.bias
                        ) * math.exp(-(t - now) / 3600)
                        nt = self.temperature_step(
                            nt, integral, outdoor, disturbance, hours
                        )
                        error = nt - target
                        score += hours * (
                            4 * max(0, error - 0.02) ** 2 + max(0, -error - 0.02) ** 2
                        )
                        lo, hi = min(lo, nt), max(hi, nt)
                        t = boundary
                    if new_start:
                        score += 0.0003  # prefer fewer switches when comfort is equal
                    command0 = command if first is None else first
                    expanded.append(
                        (
                            score,
                            nt,
                            nf,
                            on_start,
                            on_end,
                            next_ready,
                            next_id,
                            command0,
                            lo,
                            hi,
                            trace + [round(nt, 3)],
                        )
                    )
            # Keep diverse near-best continuations for every first action. A
            # global beam alone can discard early heating before it has effect.
            groups = {}
            for node in expanded:
                groups.setdefault(node[7], []).append(node)
            beam = []
            for group in groups.values():
                beam.extend(sorted(group, key=lambda n: n[0])[:12])
        best = min(beam, key=lambda n: n[0])
        coasting = [n for n in beam if n[7] == 0]
        baseline = min(coasting, key=lambda n: n[0]) if coasting else best
        # First command 1 means keep an already active, hardware-timed pulse;
        # it does not request another pulse or extend ON_TIME. Command 2 means
        # extend the active pulse (only offered when status['can_extend']).
        return dict(
            effective_seconds=best[7],
            predicted_min=best[8],
            predicted_max=best[9],
            forecast=best[10],
            wait_forecast=baseline[10],
            cost=round(best[0], 6),
            residual_heat_c_h=round(self.gain * self.filters[self.tau_index], 4),
            model_validated=self.validated,
            tau_minutes=int(self.tau * 60),
        )


class Room(Component):
    def initialize(self):
        # wiring
        self.circuit = int(self.args.get("circuit", 1))
        self.manager_app = str(self.args.get("manager_app", "fbh_manager"))

        self.valve_switch = str(self.args["valve_switch"])
        self.climate_entity = str(self.args["climate_entity"])
        self.room_temp = str(self.args["room_temp"])
        self.outdoor_temp = str(self.args["outdoor_temp"])
        self.flow_temp = str(self.args["flow_temp"])

        self.predictive_enabled = bool(self.args.get("predictive_enabled", True))
        self.control_seconds = max(
            60, int(self.args.get("control_interval_seconds", 300))
        )
        self.prediction_minutes = max(
            60, min(240, int(self.args.get("prediction_horizon_minutes", 180)))
        )
        self._prediction = None
        self._thermal = None
        self._thermal_last_save = 0
        # window
        self.window_minutes = int(self.args.get("window_minutes", 20))
        self.window_seconds = int(self.window_minutes * 60)
        self.horizon_windows = int(self.args.get("horizon_windows", 3))

        # comfort
        self.band = float(self.args.get("band", 0.20))
        self.max_duty = float(self.args.get("max_duty", 0.90))

        # delay
        self.delay_file = str(
            self.args.get("delay_file", "/conf/apps/fbh_open_delay.json")
        )
        self.open_delay_initial = int(self.args.get("open_delay_initial", 180))
        self.open_delay = self._read_open_delay()
        self.open_delay_factor = float(self.args.get("open_delay_factor", 0.60))
        self.open_delay_factor = max(0.0, min(1.0, self.open_delay_factor))

        # effective limits
        self.eff_min = int(self.args.get("eff_min_seconds", 300))
        # eff_max: maximal effektive Wärme im Fenster (window - od_eff)
        self.eff_max = int(self.args.get("eff_max_seconds", 0))  # 0 = auto
        self.min_effective_hold = int(
            self.args.get("min_effective_hold", 900)
        )  # für "viel heizen" checks

        # PI gains (sehr konservativ starten; wird über tuning/supervisor verfeinert)
        self.kp = float(self.args.get("kp", 0.40))
        self.ki = float(self.args.get("ki", 0.06))
        self.i_leak = float(self.args.get("i_leak", 0.03))
        self.i_limit = float(self.args.get("i_limit", 3.0))
        self.I = 0.0

        # forecast blend
        self.forecast_blend = float(self.args.get("forecast_blend", 0.55))  # 0..1

        # feedforward (klein!)
        self.ff_outdoor = float(
            self.args.get("ff_outdoor", 0.03)
        )  # Einfluss pro °C unter Tout_ref
        self.ff_flow = float(
            self.args.get("ff_flow", 0.03)
        )  # Einfluss pro °C unter Tflow_ref
        self.tout_ref = float(self.args.get("tout_ref", 0.0))
        self.tflow_ref = float(self.args.get("tflow_ref", 35.0))

        # anti overshoot
        self.overshoot_stop = float(
            self.args.get("overshoot_stop", 0.05)
        )  # wenn T >= SP-0.05 -> stark bremsen
        self.trend_stop_h = float(
            self.args.get("trend_stop_h", 0.50)
        )  # °C/h stark steigend -> bremsen

        # HOLD
        self.hold_err_on = float(self.args.get("hold_err_on", 0.30))
        self.hold_err_off = float(self.args.get("hold_err_off", 0.12))
        self.hold_min_progress = float(self.args.get("hold_min_progress", 0.03))
        self.hold_eff_threshold = int(self.args.get("hold_eff_threshold", 900))
        self._hold_active = False

        # history/model
        self.history_file = self.args.get("history_file")
        if not self.history_file:
            safe = self.valve_switch.replace(".", "_").replace("/", "_")
            self.history_file = f"/conf/apps/fbh_hist_{safe}.jsonl"

        self.model_file = str(
            self.args.get(
                "model_file",
                f"/conf/apps/fbh_model_{self.valve_switch.replace('.', '_')}_v5.json",
            )
        )

        self.hist_keep = int(self.args.get("history_keep", 2000))
        self.search_n = int(self.args.get("search_n", 400))
        self.learn_blend = float(self.args.get("learn_blend", 0.15))
        self.min_samples_gain = int(self.args.get("min_samples_gain", 10))
        self.min_samples_drift = int(self.args.get("min_samples_drift", 10))

        self.gain_floor = float(self.args.get("gain_floor", 0.003))
        self.gain_ceil = float(self.args.get("gain_ceil", 0.12))

        self._hist = deque(maxlen=self.hist_keep)
        self._hist_loaded = False
        self.model = self._load_model()

        # tuning-file optional
        self.tuning_file = self.args.get("tuning_file")
        self._base_band = self.band
        self._base_max_duty = self.max_duty
        self._base_eff_min = self.eff_min
        self._base_horizon = self.horizon_windows
        self.sensor_max_age = int(self.args.get("room_sensor_max_age_seconds", 7200))
        self.thermal_lead_minutes = float(self.args.get("thermal_lead_minutes", 20))
        self._retry_handle = None
        self._last_reason = None
        self._allocation_limited = False
        self._samples = deque(maxlen=30)

        # Sensor supervision: an unchanged value is only suspicious when the
        # validated thermal model expects a clear change (0.1 K sensors can
        # legitimately stay constant for many hours). Hard limit as last resort.
        self.sensor_hard_max_age = int(
            self.args.get("room_sensor_hard_max_age_seconds", 86400)
        )
        self.freeze_threshold = float(self.args.get("sensor_freeze_threshold", 0.4))
        self.freeze_confirm = int(self.args.get("sensor_freeze_confirm_seconds", 1800))
        # Fallback heating while the room sensor is unusable.
        self.fallback_enabled = bool(self.args.get("sensor_fallback_enabled", True))
        self.fallback_max_duty = max(
            0.0, min(0.9, float(self.args.get("sensor_fallback_max_duty", 0.5)))
        )
        self.fallback_factor = float(self.args.get("sensor_fallback_duty_factor", 0.9))
        self.fallback_offset = float(
            self.args.get("sensor_fallback_setpoint_offset", 0.2)
        )
        self.fallback_max_hours = float(self.args.get("sensor_fallback_max_hours", 72))
        self.fallback_credit_cap = 1800
        # Per room: continuous demand keeps the valve open (ON_TIME re-armed)
        # instead of OFF pause + new opening delay. Helps capacity-limited rooms.
        self.pulse_extension = bool(self.args.get("pulse_extension", False))
        # Home Assistant notifications.
        self.notify_enabled = bool(self.args.get("notify_enabled", True))
        self.notify_service = self.args.get("notify_service")
        self.notify_sensor_delay = int(
            self.args.get("notify_sensor_delay_seconds", 900)
        )
        self.notify_repeat = int(float(self.args.get("notify_repeat_hours", 6)) * 3600)
        self.cold_alarm_delta = float(self.args.get("cold_alarm_delta", 0.5))
        self.cold_alarm_seconds = int(
            float(self.args.get("cold_alarm_hours", 3)) * 3600
        )
        self.cold_alarm_min_rise = float(self.args.get("cold_alarm_min_rise", 0.15))
        self.room_key = str(self.name).removeprefix("fbh_ki_")
        self._sensor_seen = None
        self._sensor_good_at = None
        self._sensor_bad_since = None
        self._sensor_latched = None
        self._sensor_age = 0.0
        self._freeze_since = None
        self._fb = None
        self._cold_since = None
        self._cold_sp = None
        self._cold_trend = deque()
        self._init_at = time.time()
        self._notify_at = {}
        self._fmt_cache = {}
        # "?" = unknown after a reload: re-created or (after 15 min) dismissed.
        self._notified = {f"fbh_{self.room_key}_{k}": "?" for k in ("sensor", "cold")}

        # state
        self._pending = None
        self._last_T = None
        self._last_ts = None
        self._last_SP = None

        now = time.time()
        valve = self.get_state(self.valve_switch, attribute="all") or {}
        self._valve_state = str(valve.get("state", "unknown")).lower()
        changed = self._state_timestamp(valve.get("last_changed"), now)
        self._last_on_ts = changed if self._valve_state == "on" else None
        self._last_off_ts = changed if self._valve_state == "off" else now
        self._meter_ts = now
        self._meter_on = self._meter_eff = self._meter_unknown = 0.0
        if self.predictive_enabled:
            room = self._to_float(self.get_state(self.room_temp))
            self._thermal_room = room if room is not None else 22.0
            self._thermal_outdoor = self._to_float(self.get_state(self.outdoor_temp))
            self._thermal_flow = self._to_float(self.get_state(self.flow_temp))
            self._thermal = ThermalPredictor(
                self._thermal_room, now, self.model.get("thermal_predictor")
            )
            self._restore_sensor_state(self.model.get("sensor"))
            # A valve already on at startup has charged the floor. Retain at
            # least the amount implied by its observable continuous ON age.
            if self._valve_state == "on":
                age = max(0, now - changed - self.open_delay * self.open_delay_factor)
                source = self._thermal.flow_factor(
                    self._thermal_flow, self._thermal_room
                )
                for i, tau in enumerate(self._thermal.TAUS):
                    self._thermal.filters[i] = max(
                        self._thermal.filters[i],
                        source * (1 - math.exp(-age / (tau * 3600))),
                    )
        self.listen_state(self._on_valve_state, self.valve_switch)
        self.listen_state(self._input_changed, self.climate_entity)
        self.listen_state(
            self._input_changed, self.climate_entity, attribute="temperature"
        )
        self.listen_state(self._room_changed, self.room_temp)

        # schedule
        self._schedule_retry(2)
        interval = (
            self.control_seconds if self.predictive_enabled else self.window_seconds
        )
        self.run_every(self._tick, self._next_window_start(), interval)

        self.log(
            f"[FBH-KI V5] gestartet | {self.valve_switch} | window={self.window_minutes}min horizon={self.horizon_windows} "
            f"| band=±{self.band:.2f} PI(kp={self.kp:.2f},ki={self.ki:.2f}) od={self.open_delay}s"
        )

        if self.predictive_enabled:
            self.log(
                f"[FBH-MPC] active | replan={self.control_seconds}s lookahead={self.prediction_minutes}min "
                f"thermal model validated={self._thermal.validated}"
            )

    # ---------- helpers ----------
    def _next_window_start(self):
        now = self.datetime()
        epoch = int(time.time())
        interval = (
            self.control_seconds if self.predictive_enabled else self.window_seconds
        )
        next_epoch = ((epoch // interval) + 1) * interval
        delay = max(1, next_epoch - epoch)
        return now + timedelta(seconds=delay + 2)

    def _to_float(self, v):
        try:
            if v is None:
                return None
            s = str(v).strip().lower()
            if s in ("unknown", "unavailable", ""):
                return None
            value = float(s)
            return value if math.isfinite(value) else None
        except Exception:
            return None

    def _on_valve_state(self, entity, attribute, old, new, kwargs):
        ts = time.time()
        self._set_valve_state(str(new).lower(), ts, ts)

    def _set_valve_state(self, state, now, changed):
        self._account_valve(now)
        if state == self._valve_state:
            return
        self._valve_state = state
        if state == "on":
            self._last_on_ts = changed
        elif state == "off":
            self._last_off_ts = changed

    def _refresh_valve(self):
        # A missed callback (e.g. across an HA/CCU reconnect) must not leave the
        # valve 'unknown' until its next real transition.
        raw = self.get_state(self.valve_switch, attribute="all")
        if not isinstance(raw, dict) or raw.get("state") is None:
            return
        state = str(raw["state"]).lower()
        if state != self._valve_state:
            now = time.time()
            self.log(
                f"[FBH-KI V5] {self.valve_switch}: valve state resync {self._valve_state} -> {state}"
            )
            self._set_valve_state(
                state, now, self._state_timestamp(raw.get("last_changed"), now)
            )

    @staticmethod
    def _state_timestamp(value, fallback):
        try:
            return min(
                time.time(),
                datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp(),
            )
        except (ValueError, TypeError):
            return fallback

    def _account_valve(self, now):
        dt = max(0, now - self._meter_ts)
        if self._thermal is not None and dt > 0:
            cursor = self._meter_ts
            opened = (
                self._last_on_ts or now
            ) + self.open_delay * self.open_delay_factor
            while cursor < now:
                end = min(now, cursor + 300)
                if cursor < opened < end:
                    end = opened
                self._thermal.advance(
                    end - cursor,
                    self._valve_state == "on" and cursor >= opened,
                    self._thermal_room,
                    self._thermal_outdoor,
                    self._thermal_flow,
                    valid=self._valve_state in ("on", "off") and dt <= 1800,
                )
                cursor = end
        if self._valve_state == "on":
            self._meter_on += dt
            opened = (
                self._last_on_ts or now
            ) + self.open_delay * self.open_delay_factor
            self._meter_eff += max(0, now - max(self._meter_ts, opened))
        elif self._valve_state != "off":
            self._meter_unknown += dt
        self._meter_ts = now

    def _schedule_retry(self, delay=30):
        if self._retry_handle is None:
            self._retry_handle = self.run_in(self._retry, delay)

    def _retry(self, kwargs):
        self._retry_handle = None
        self._tick(kwargs)

    def _input_changed(self, entity, attribute, old, new, kwargs):
        if attribute == "temperature" and self._pending:
            self._pending["learning_eligible"] = False
        if self._retry_handle:
            self.cancel_timer(self._retry_handle)
            self._retry_handle = None
        self._schedule_retry(1)

    def _room_changed(self, entity, attribute, old, new, kwargs):
        value = self._to_float(new)
        sp = self._to_float(
            self.get_state(self.climate_entity, attribute="temperature")
        )
        if (
            value is None
            or not -20 <= value <= 60
            or self._to_float(old) is None
            or (sp is not None and value >= sp + self.band)
        ):
            self._input_changed(entity, attribute, old, new, kwargs)

    def _read_open_delay(self) -> int:
        try:
            if os.path.exists(self.delay_file):
                with open(self.delay_file, "r", encoding="utf-8") as f:
                    d = json.load(f) or {}
                entry = d.get(self.valve_switch)
                if isinstance(entry, dict) and "open_delay" in entry:
                    return max(30, min(600, int(entry["open_delay"])))
                if isinstance(entry, (int, float)):
                    return max(30, min(600, int(entry)))
        except Exception:
            pass
        return max(30, min(600, int(self.open_delay_initial)))

    def _apply_tuning(self):
        self.band = self._base_band
        self.eff_min = self._base_eff_min
        self.max_duty = self._base_max_duty
        self.horizon_windows = self._base_horizon
        tf = self.tuning_file
        if not tf or not os.path.exists(tf):
            return
        try:
            with open(tf, "r", encoding="utf-8") as f:
                t = json.load(f) or {}
            # Legacy tuning was derived from requested heat and may be months old.
            if (
                t.get("schema_version") != 2
                or not 0 <= time.time() - float(t.get("updated_at", 0)) <= 7 * 86400
            ):
                return
            cap = self._to_float(t.get("softstart_max_duty"))
            if cap is not None:
                self.max_duty = min(self._base_max_duty, max(0.65, cap))
        except Exception:
            return

    # ---------- history/model ----------
    def _load_history(self):
        if self._hist_loaded:
            return
        self._hist_loaded = True
        try:
            if os.path.exists(self.history_file):
                with open(self.history_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            record = json.loads(line)
                            if isinstance(record, dict):
                                self._hist.append(record)
                        except Exception:
                            pass
        except Exception:
            pass

    def _append_history(self, rec: dict):
        self._load_history()
        try:
            os.makedirs(os.path.dirname(self.history_file), exist_ok=True)
            if (
                os.path.exists(self.history_file)
                and os.path.getsize(self.history_file) >= 12_000_000
            ):
                os.replace(self.history_file, self.history_file + ".1")
            with open(self.history_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._hist.append(rec)
        except Exception as exc:
            self.log(f"[FBH-KI V5] history write failed: {exc}", level="WARNING")

    def _load_model(self):
        default = {
            "schema_version": 2,
            "gain_c_per_min": 0.010,
            "drift_c_per_win": -0.05,
        }
        try:
            if os.path.exists(self.model_file):
                with open(self.model_file, "r", encoding="utf-8") as f:
                    d = json.load(f) or {}
                if d.get("schema_version") == 2:
                    for k in ("gain_c_per_min", "drift_c_per_win"):
                        value = self._to_float(d.get(k))
                        if value is not None:
                            default[k] = value
                    if isinstance(d.get("thermal_predictor"), dict):
                        default["thermal_predictor"] = d["thermal_predictor"]
                    if isinstance(d.get("sensor"), dict):
                        default["sensor"] = d["sensor"]
        except Exception:
            pass
        return default

    def _save_model(self):
        try:
            os.makedirs(os.path.dirname(self.model_file), exist_ok=True)
            tmp = self.model_file + ".tmp"
            if self._thermal is not None:
                self.model["thermal_predictor"] = self._thermal.snapshot(time.time())
                seen = getattr(self, "_sensor_seen", None)
                self.model["sensor"] = dict(
                    seen=list(seen) if seen else None,
                    good_at=getattr(self, "_sensor_good_at", None),
                    latched=getattr(self, "_sensor_latched", None),
                )
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.model, f, ensure_ascii=False, indent=2, allow_nan=False)
            os.replace(tmp, self.model_file)
        except Exception as exc:
            self.log(f"[FBH-KI V5] model write failed: {exc}", level="WARNING")

    def _learning_rows(self):
        self._load_history()
        now = time.time()
        for r in list(self._hist)[-self.search_n :]:
            try:
                if r.get("schema_version") != 2 or not r.get("learning_eligible"):
                    continue
                if not 0 <= now - r["ts_end"] <= 7 * 86400:
                    continue
                if not all(
                    math.isfinite(float(r[k]))
                    for k in ("eff_seconds", "T_start", "T_end", "duration_s")
                ):
                    continue
                yield r
            except (ValueError, TypeError, KeyError):
                continue

    def _estimate_gain(self):
        samples = []
        for r in self._learning_rows():
            eff = r["eff_seconds"]
            delta = r["T_end"] - r["T_start"]
            if eff < self.eff_min or not 0.03 <= delta <= 1.0:
                continue
            # Separate the estimated background loss from heating response.
            drift = (
                self.model["drift_c_per_win"] * r["duration_s"] / self.window_seconds
            )
            gain = (delta - drift) / (eff / 60.0)
            if self.gain_floor <= gain <= self.gain_ceil:
                samples.append(gain)
        if len(samples) < self.min_samples_gain:
            return None
        return sorted(samples)[len(samples) // 2]

    def _estimate_drift(self):
        samples = []
        for r in self._learning_rows():
            # Exclude post-heating residual heat and windows with actual ON time.
            if (
                r["observed_on_seconds"] > 1
                or r.get("off_seconds", 0) < self.window_seconds
            ):
                continue
            delta = r["T_end"] - r["T_start"]
            if abs(delta) <= 0.5:
                samples.append(delta * self.window_seconds / r["duration_s"])
        if len(samples) < self.min_samples_drift:
            return None
        return sorted(samples)[len(samples) // 2]

    def _finalize_previous(self, T_now):
        now = time.time()
        self._account_valve(now)
        if not self._pending:
            return
        if (
            self.predictive_enabled
            and now - self._pending["ts_start"] < self.window_seconds - 60
        ):
            return
        rec = dict(self._pending)
        self._pending = None
        on0, eff0, unknown0 = rec.pop("meter_start")
        rec.update(
            ts_end=now,
            T_end=float(T_now),
            duration_s=now - rec["ts_start"],
            observed_on_seconds=round(self._meter_on - on0, 2),
            eff_seconds=round(self._meter_eff - eff0, 2),
            unknown_valve_seconds=round(self._meter_unknown - unknown0, 2),
        )
        rec["learning_eligible"] = bool(
            rec.get("learning_eligible", True)
            and 0.75 * self.window_seconds
            <= rec["duration_s"]
            <= 1.25 * self.window_seconds
            and rec["unknown_valve_seconds"] == 0
            and abs(rec["T_end"] - rec["T_start"]) <= 1.0
        )
        requested = rec["requested_eff_seconds"]
        self._allocation_limited = (
            requested >= self.eff_min and rec["eff_seconds"] < 0.7 * requested
        )
        self._append_history(rec)
        if not rec["learning_eligible"]:
            return
        if self.predictive_enabled:
            return  # the lag model learns separately from chronological holdout
        g, d = self._estimate_gain(), self._estimate_drift()
        if g is not None:
            self.model["gain_c_per_min"] = max(
                self.gain_floor,
                min(
                    self.gain_ceil,
                    (1 - self.learn_blend) * self.model["gain_c_per_min"]
                    + self.learn_blend * g,
                ),
            )
        if d is not None:
            self.model["drift_c_per_win"] = max(
                -0.5,
                min(
                    0.5,
                    (1 - self.learn_blend) * self.model["drift_c_per_win"]
                    + self.learn_blend * d,
                ),
            )
        self._save_model()

    def _safe_off(self, reason):
        self._prediction = None
        now = time.time()
        self._account_valve(now)
        if self._thermal is not None:
            self._thermal.window_valid = False
            if now - self._thermal_last_save >= self.window_seconds:
                self._save_model()
                self._thermal_last_save = now
        self._pending = None
        self.I = 0.0
        self._hold_active = False
        self._allocation_limited = False
        self._last_ts = None
        self._samples.clear()
        self._send_request(0, 0, False, force_off=True)
        if reason != self._last_reason:
            self.log(f"[FBH-KI V5] {self.valve_switch}: {reason}")
            self._last_reason = reason
        self._schedule_retry(60)

    def _tick(self, kwargs):
        if self._retry_handle:
            self.cancel_timer(self._retry_handle)
            self._retry_handle = None
        self._apply_tuning()
        self._refresh_valve()
        now = time.time()
        mode = str(self.get_state(self.climate_entity)).lower()
        if mode not in ("heat", "auto"):
            self._fallback_end(now, f"thermostat mode {mode}")
            self._cold_since = None
            self._notify("cold", None)
            self._safe_off(f"Thermostat mode {mode}")
            return
        room = self.get_state(self.room_temp, attribute="all") or {}
        T = self._to_float(room.get("state"))
        SP = self._to_float(
            self.get_state(self.climate_entity, attribute="temperature")
        )
        updated = self._state_timestamp(room.get("last_updated"), 0)
        if SP is None or not 5 <= SP <= 35:
            self._fallback_end(now, "invalid setpoint")
            self._safe_off("Invalid setpoint")
            return
        Tout = self._to_float(self.get_state(self.outdoor_temp))
        Tflow = self._to_float(self.get_state(self.flow_temp))
        if Tout is not None and not -50 <= Tout <= 60:
            Tout = None
        if Tflow is not None and not 0 <= Tflow <= 90:
            Tflow = None
        problem = self._sensor_problem(T, updated, now)
        if problem:
            self._sensor_unusable(problem, SP, Tout, Tflow, now)
            return
        self._sensor_ok(T, SP, now)
        self._last_reason = None
        self._finalize_previous(T)
        if self.predictive_enabled:
            self._predictive_tick(T, SP, Tout, Tflow, now)
            return
        # Real elapsed time prevents retry/setpoint callbacks accelerating PI.
        dt_win = (
            min(2.0, max(0.0, (now - self._last_ts) / self.window_seconds))
            if self._last_ts is not None
            else 0.0
        )
        self._last_ts = now
        if not self._samples or now - self._samples[-1][0] >= 60:
            self._samples.append((now, T))
        while self._samples and self._samples[0][0] < now - 3600:
            self._samples.popleft()
        trend_h = 0.0
        if self._samples and now - self._samples[0][0] >= 300:
            trend_h = (T - self._samples[0][1]) / (now - self._samples[0][0]) * 3600
        off_seconds = (
            max(0, now - self._last_off_ts) if self._valve_state == "off" else 0
        )
        self.open_delay = self._read_open_delay()
        od_eff = int(round(self.open_delay * self.open_delay_factor))
        eff_max = max(0, self.window_seconds - od_eff)
        if self.eff_max > 0:
            eff_max = min(eff_max, self.eff_max)
        gain = max(self.gain_floor, min(self.gain_ceil, self.model["gain_c_per_min"]))
        drift = max(-0.5, min(0.5, self.model["drift_c_per_win"]))
        err = SP - T
        if self._last_SP is not None and abs(SP - self._last_SP) >= 0.2:
            self.I *= 0.2
        self._last_SP = SP
        if err >= self.hold_err_on:
            self._hold_active = True
        elif err <= self.hold_err_off:
            self._hold_active = False
        self.I *= (1 - self.i_leak) ** dt_win
        if not (err > 0 and self._allocation_limited):
            self.I += err * dt_win
        self.I = max(0, min(self.i_limit, self.I))
        u_pi = max(0, self.kp * err + self.ki * self.I)
        horizon = max(1, self.horizon_windows)
        u_req = max(
            0,
            (SP - 0.05 - T - drift * horizon) / (gain * self.window_minutes * horizon),
        )
        u_req = min(self.max_duty, u_req)
        ff = 0.0
        if Tout is not None:
            ff += self.ff_outdoor * max(0, self.tout_ref - Tout)
        if Tflow is not None:
            ff += self.ff_flow * max(0, self.tflow_ref - Tflow)
        blend = max(0, min(1, self.forecast_blend))
        u = (1 - blend) * u_pi + blend * u_req + min(0.25, ff)
        if self._hold_active:
            u = self.max_duty
        predicted = T + max(0, trend_h) * self.thermal_lead_minutes / 60
        # Heat-only control: no residual forecast/feedforward above setpoint.
        brake = T >= SP or (
            predicted >= SP and trend_h >= self.trend_stop_h and err < self.hold_err_on
        )
        if brake:
            u = 0.0
            self._hold_active = False
            self.I *= 0.5**dt_win
        elif T >= SP - self.overshoot_stop:
            u *= 0.4
        u = max(0, min(self.max_duty, u))
        if u >= self.max_duty and err > 0:
            self.I *= 0.8**dt_win
        eff = min(eff_max, int(round(u * self.window_seconds)))
        # Never round small demand UP; the manager collects it into long pulses.
        force_off = T >= SP + self.band
        if not self._send_request(
            eff, max(0, err), self._hold_active, force_off=force_off
        ):
            self._schedule_retry()
        self._pending = dict(
            schema_version=2,
            learning_eligible=not force_off,
            ts_start=now,
            SP=SP,
            T_start=T,
            Tout=Tout,
            Tflow=Tflow,
            err=err,
            trend_h=trend_h,
            off_seconds=off_seconds,
            requested_eff_seconds=eff,
            meter_start=(self._meter_on, self._meter_eff, self._meter_unknown),
            u=u,
            gain_c_per_min=gain,
            drift_c_per_win=drift,
            open_delay=self.open_delay,
            open_delay_eff=od_eff,
            window_s=self.window_seconds,
            horizon=horizon,
            hold_active_before=self._hold_active,
        )
        self.log(
            f"[FBH-KI V5] {self.valve_switch} T={T:.2f} SP={SP:.2f} err={err:+.2f} "
            f"trend={trend_h:+.2f}/h request={eff}s HOLD={self._hold_active} allocation_limited={self._allocation_limited}",
            level="DEBUG",
        )

    # ---------- sensor supervision / fallback / notifications ----------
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
            self._fmt_cache[ts] = (
                text  # stable text: no re-creation at minute boundaries
            )
        return text

    def _ha_call(self, service, **data):
        result = self.call_service(service, **data)
        if result is False or (
            isinstance(result, dict)
            and (result.get("success") is False or result.get("error"))
        ):
            raise RuntimeError(f"{service} rejected: {result}")

    def _notify(self, key, message):
        """Create/dismiss an HA persistent notification; active ones are
        re-asserted every notify_repeat (they do not survive an HA restart)."""
        if not self.notify_enabled:
            return
        nid = f"fbh_{self.room_key}_{key}"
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
                self._ha_call("persistent_notification/dismiss", notification_id=nid)
            else:
                self._ha_call(
                    "persistent_notification/create",
                    title="FBH Heizung",
                    message=message,
                    notification_id=nid,
                )
                if self.notify_service and current != message:
                    self._ha_call(
                        str(self.notify_service).replace(".", "/", 1),
                        title="FBH Heizung",
                        message=message,
                    )
            self._notified[nid] = message
            self._notify_at[nid] = now
        except Exception as exc:
            self.log(f"[FBH-KI V5] notification failed: {exc}", level="WARNING")

    def _restore_sensor_state(self, saved):
        try:
            if (
                self._thermal.shadow is None
                or not isinstance(saved, dict)
                or not saved.get("seen")
            ):
                return
            seen = saved["seen"]
            self._sensor_seen = (float(seen[0]), float(seen[1]))
            self._sensor_good_at = float(saved.get("good_at") or seen[0])
            latched = saved.get("latched")
            self._sensor_latched = latched if latched in ("stale", "frozen") else None
        except (KeyError, TypeError, ValueError, IndexError):
            self._sensor_seen = None

    def _freeze_limit(self):
        try:
            rmse = float(self._thermal.validation_3h_rmse or 0.0)
        except (TypeError, ValueError):
            rmse = 0.0
        return max(self.freeze_threshold, min(1.0, 3 * rmse))

    def _sensor_problem(self, T, updated, now):
        """None if the reading is usable, else 'invalid', 'stale' or 'frozen'."""
        if T is None or not -20 <= T <= 60:
            return "invalid"
        age = now - updated
        self._sensor_age = age
        th = self._thermal
        if th is None:
            return (
                "stale"
                if self.sensor_max_age > 0 and age > self.sensor_max_age
                else None
            )
        self._account_valve(now)
        hard = self.sensor_hard_max_age > 0 and age > self.sensor_hard_max_age
        if self._sensor_seen != (updated, T):
            self._sensor_seen = (updated, T)
            self._sensor_good_at = updated or now
            self._sensor_latched = None
            self._freeze_since = None
            th.start_shadow(T)
            if not hard:
                return None
        if self._sensor_latched:
            return self._sensor_latched  # stays unusable until the value changes
        if hard:
            self._sensor_latched = "stale"
        elif (
            th.validated
            and self.sensor_max_age > 0
            and age > self.sensor_max_age
            and abs(th.shadow_deviation()) >= self._freeze_limit()
        ):
            if self._freeze_since is None:
                self._freeze_since = now
            if now - self._freeze_since >= self.freeze_confirm:
                self._sensor_latched = "frozen"
        else:
            self._freeze_since = None
        return self._sensor_latched

    def _sensor_unusable(self, problem, SP, Tout, Tflow, now):
        reason = {
            "invalid": "Room temperature invalid",
            "stale": "Room temperature stale",
            "frozen": "Room temperature frozen",
        }[problem]
        if self._sensor_bad_since is None:
            self._sensor_bad_since = now
            if problem == "frozen":
                self.log(
                    f"[FBH-KI V5] {self.valve_switch}: {self.room_temp} unchanged since "
                    f"{self._fmt(self._sensor_good_at or now)}, model expects "
                    f"{self._thermal.shadow_deviation():+.2f}K",
                    level="WARNING",
                )
        self._cold_since = None
        self._notify("cold", None)  # the reading says nothing about the room now
        self._prediction = None
        duty = self._fallback_tick(reason, SP, Tout, Tflow, now)
        if now - self._sensor_bad_since < self.notify_sensor_delay:
            return
        text = {
            "invalid": "liefert keinen gültigen Wert",
            "stale": f"meldet seit über {self.sensor_hard_max_age / 3600:.0f} h keinen neuen Wert",
            "frozen": "hängt: der Wert ändert sich nicht, obwohl das Wärmemodell eine deutliche Änderung erwartet",
        }[problem]
        last = (
            f" Letzter gültiger Wert: {self._fmt(self._sensor_good_at)}."
            if self._sensor_good_at
            else ""
        )
        action = (
            f"Notbetrieb mit {duty:.0%} Grundlast."
            if duty is not None
            else "Heizung in diesem Raum aus."
        )
        self._notify(
            "sensor",
            f"{self.room_key}: Raumsensor {self.room_temp} {text}.{last} {action}",
        )

    def _sensor_ok(self, T, SP, now):
        if self._sensor_bad_since is not None:
            self.log(
                f"[FBH-KI V5] {self.valve_switch}: room sensor ok again after "
                f"{(now - self._sensor_bad_since) / 60:.0f} min"
            )
            self._sensor_bad_since = None
        self._fallback_end(now, "sensor ok")
        self._notify("sensor", None)
        # Comfort watchdog, independent of the cause (valve, flow, actuator, model):
        # long deficit AND no recovery AND a sensor that demonstrably still reports.
        # A setpoint change restarts the timer.
        if self._cold_sp is None or abs(SP - self._cold_sp) > 0.05:
            self._cold_sp, self._cold_since = SP, None
        self._cold_trend.append((now, T))
        while (
            self._cold_trend
            and self._cold_trend[0][0] < now - self.cold_alarm_seconds - 900
        ):
            self._cold_trend.popleft()
        alive = self.sensor_max_age <= 0 or self._sensor_age <= self.sensor_max_age
        deficit = SP - T
        if deficit >= self.cold_alarm_delta:
            if self._cold_since is None:
                self._cold_since = now
            elif (
                self.cold_alarm_seconds > 0
                and now - self._cold_since >= self.cold_alarm_seconds
                and alive
            ):
                ref = next(
                    (
                        t
                        for ts, t in self._cold_trend
                        if ts >= now - self.cold_alarm_seconds
                    ),
                    T,
                )
                if T - ref < self.cold_alarm_min_rise:
                    self._notify(
                        "cold",
                        f"{self.room_key}: seit {self._fmt(self._cold_since)} mehr als "
                        f"{self.cold_alarm_delta:.1f} K unter Soll ({SP:.1f} °C) und wird "
                        f"nicht wärmer. Bitte Aktor, Ventil und Vorlauf prüfen.",
                    )
        elif deficit < self.cold_alarm_delta - 0.2:
            self._cold_since = None
            self._notify("cold", None)

    def _history_duty(self, Tout, days=7, min_rows=72):
        """Mean delivered duty and setpoint of comparable recent windows."""
        self._load_history()
        now = time.time()
        eff = dur = spw = 0.0
        rows = 0
        for r in list(self._hist)[-3000:]:
            try:
                if (
                    r.get("schema_version") != 2
                    or not 0 <= now - float(r["ts_end"]) <= days * 86400
                ):
                    continue
                if float(r.get("unknown_valve_seconds", 0)) > 0:
                    continue
                t = r.get("Tout")
                if Tout is not None and (t is None or abs(float(t) - Tout) > 3):
                    continue
                e, d, sp = (
                    float(r["eff_seconds"]),
                    float(r["duration_s"]),
                    float(r["SP"]),
                )
                if (
                    not (math.isfinite(e) and math.isfinite(d) and math.isfinite(sp))
                    or d <= 0
                ):
                    continue
                eff += max(0.0, e)
                dur += d
                spw += sp * d
                rows += 1
            except (KeyError, TypeError, ValueError):
                continue
        return (eff / dur, spw / dur) if rows >= min_rows and dur > 0 else None

    def _fallback_duty(self, SP, Tout, Tflow):
        hist = self._history_duty(Tout)
        if hist is not None:
            duty, sp_hist = hist
            if Tout is not None and sp_hist - Tout > 2:
                duty *= max(
                    0.0, (SP - Tout) / (sp_hist - Tout)
                )  # heat loss ~ indoor-outdoor difference
            return max(
                0.0, min(self.fallback_max_duty, duty * self.fallback_factor)
            ), "history"
        if self._thermal.validated:
            duty = self._thermal.steady_duty(SP - self.fallback_offset, Tout, Tflow)
            if duty is not None:
                return max(0.0, min(self.fallback_max_duty, duty)), "model"
        return None, None

    def _fallback_end(self, now, why):
        if self._fb is not None:
            self.log(
                f"[FBH-KI V5] {self.valve_switch}: fallback ended after "
                f"{(now - self._fb['start']) / 60:.0f} min ({why})"
            )
            self._fb = None

    def _fallback_tick(self, reason, SP, Tout, Tflow, now):
        """Open-loop base load while the room sensor is unusable. Returns the
        duty in use, or None if the room was switched off instead."""
        th = self._thermal
        if self._fb is not None and abs(SP - self._fb["sp"]) >= 0.3:
            self._fallback_end(now, "setpoint changed")
        fb = self._fb
        if fb is None:
            duty = source = None
            if self.fallback_enabled and th is not None:
                duty, source = self._fallback_duty(SP, Tout, Tflow)
            if duty is None:
                self._safe_off(reason)
                return None
            self._account_valve(now)
            fb = self._fb = dict(
                start=now,
                t=now,
                eff=self._meter_eff,
                credit=0.0,
                duty=duty,
                source=source,
                sp=SP,
            )
            self.log(
                f"[FBH-KI V5] {self.valve_switch}: {reason} - fallback heating "
                f"{duty:.0%} duty ({source})",
                level="WARNING",
            )
        if now - fb["start"] > self.fallback_max_hours * 3600:
            self._safe_off(reason + " (fallback expired)")
            return None
        self._account_valve(now)
        # Credit = base load owed minus effective valve seconds delivered; bounded
        # so an outage of the manager/valve is not followed by a burst.
        fb["credit"] = min(
            self.fallback_credit_cap,
            fb["credit"] + fb["duty"] * (now - fb["t"]) - (self._meter_eff - fb["eff"]),
        )
        fb["t"], fb["eff"] = now, self._meter_eff
        th.window_valid = False
        self._pending = None
        self._last_ts = None
        self._thermal_outdoor, self._thermal_flow = Tout, Tflow
        if th.shadow is not None:
            self._thermal_room = th.shadow
        warm = th.shadow is not None and th.shadow >= SP  # model estimate of the room
        eff = 0
        try:
            manager = self.get_app(self.manager_app)
            if manager is None:
                raise RuntimeError("Heating manager unavailable")
            status = manager.get_heat_status(self.valve_switch)
            pulse = max(
                status["min_effective"], status["min_on"] - status["open_delay_eff"]
            )
            if status["state"] not in ("on", "off"):
                eff = 0
            elif status["active"]:
                eff = pulse  # keep the running hardware-timed pulse; never extends it
            elif fb["credit"] >= pulse and not warm:
                eff = int(min(fb["credit"], 900, status["max_effective"]))
        except Exception as exc:
            self.log(
                f"[FBH-KI V5] fallback failed for {self.valve_switch}: {exc}",
                level="ERROR",
            )
            eff = 0
        if not self._send_request(eff, 0.0, False):
            self._schedule_retry()
        if reason != self._last_reason:
            self.log(f"[FBH-KI V5] {self.valve_switch}: {reason}")
            self._last_reason = reason
        est = f" model_T={th.shadow:.2f}" if th.shadow is not None else ""
        self.log(
            f"[FBH-FB] {self.valve_switch} duty={fb['duty']:.0%} credit={fb['credit']:.0f}s action={eff}s{est}",
            level="DEBUG",
        )
        if now - self._thermal_last_save >= self.window_seconds:
            self._save_model()
            self._thermal_last_save = now
        return fb["duty"]

    def _predictive_tick(self, T, SP, Tout, Tflow, now):
        thermal = self._thermal
        # Readings older than the soft limit only train the model while it agrees
        # with them (a freeze must not be learnt before it is detected).
        fresh = (
            self._sensor_age <= self.sensor_max_age
            or abs(thermal.shadow_deviation()) < 0.5 * self._freeze_limit()
        )
        thermal.observe(T, now, valid=self._valve_state in ("on", "off") and fresh)
        self._thermal_room, self._thermal_outdoor, self._thermal_flow = T, Tout, Tflow
        self._last_SP, self._last_ts = SP, now
        self._hold_active = False  # a temperature deficit must not bypass foresight
        self.I = 0.0
        try:
            manager = self.get_app(self.manager_app)
            if manager is None:
                raise RuntimeError("Heating manager unavailable")
            status = manager.get_heat_status(self.valve_switch)
            status = dict(
                status,
                can_extend=self.pulse_extension and bool(status.get("can_extend")),
            )
            maximum = min(
                status["max_effective"],
                int(self.max_duty * self.window_seconds),
                self.window_seconds - status["open_delay_eff"],
            )
            if self.eff_max > 0:
                maximum = min(maximum, self.eff_max)
            suppress = status["state"] not in ("on", "off") or T >= SP + 0.05
            plan = thermal.plan(
                T,
                SP,
                Tout,
                Tflow,
                now,
                status,
                maximum,
                self.prediction_minutes,
                stop_first=suppress,
            )
            eff = plan["effective_seconds"]
            if suppress:
                eff = 0
            force_off = T >= SP + self.band
            # Cold predicted rooms get priority; no unconditional full-duty HOLD.
            deficit = max(0, SP - T, SP - min(plan["wait_forecast"][:3]))
            if not self._send_request(
                eff,
                deficit,
                False,
                force_off=force_off,
                extend=eff == 2 and status["active"] and status["can_extend"],
            ):
                self._schedule_retry()
            self._prediction = dict(
                plan,
                issued_effective_seconds=eff,
                at=now,
                allocation_wait_seconds=round(status["available_in"]),
            )
            if self._pending is None:
                self._pending = dict(
                    schema_version=2,
                    learning_eligible=not force_off,
                    ts_start=now,
                    SP=SP,
                    T_start=T,
                    Tout=Tout,
                    Tflow=Tflow,
                    err=SP - T,
                    requested_eff_seconds=0,
                    off_seconds=max(0, now - self._last_off_ts)
                    if self._valve_state == "off"
                    else 0,
                    meter_start=(self._meter_on, self._meter_eff, self._meter_unknown),
                    window_s=self.window_seconds,
                    predictive=True,
                    prediction=self._prediction,
                )
            # Latest absolute pulse proposal; repeated 5-minute plans are not
            # summed as if each had delivered another complete heating pulse.
            if not status["active"]:
                self._pending["requested_eff_seconds"] = max(
                    self._pending["requested_eff_seconds"], eff
                )
            if now - self._thermal_last_save >= self.window_seconds:
                self._save_model()
                self._thermal_last_save = now
            action = (
                ("extend" if eff == 2 else "continue")
                if status["active"] and eff > 0
                else f"{eff}s"
            )
            if status["state"] not in ("on", "off"):
                action += f" blocked(valve {status['state']})"
            self.log(
                f"[FBH-MPC] {self.valve_switch} T={T:.2f} SP={SP:.2f} action={action} "
                f"forecast={plan['predicted_min']:.2f}..{plan['predicted_max']:.2f} "
                f"stored_heat={plan['residual_heat_c_h']:.3f}C/h tau={plan['tau_minutes']}min "
                f"validated={thermal.validated} samples={len(thermal.observations)}",
                level="DEBUG",
            )
        except Exception as exc:
            # Do not leave queued model decisions alive after a planning error.
            self._prediction = None
            self._last_reason = "planning_error"
            self._send_request(0, 0, False)
            self.log(
                f"[FBH-MPC] planning failed for {self.valve_switch}: {exc}",
                level="ERROR",
            )
            self._schedule_retry()

    def _send_request(
        self, eff_seconds, priority, hold_active, force_off=False, extend=False
    ):
        try:
            self.last_request = (int(eff_seconds), bool(force_off), bool(extend))
            mgr = self.get_app(self.manager_app)
            if mgr is None:
                raise RuntimeError(f"manager_app '{self.manager_app}' not found")
            extra = dict(extend=True) if extend else {}
            mgr.request_heat(
                self.circuit,
                self.valve_switch,
                int(eff_seconds),
                float(priority),
                hold_active=bool(hold_active),
                force_off=force_off,
                accumulate=not self.predictive_enabled,
                **extra,
            )
            return True
        except Exception as exc:
            self.log(f"[FBH-KI V5] manager request failed: {exc}", level="ERROR")
            return False

    def terminate(self):
        # Preserve residual floor heat on a normal reload; the hardware pulse
        # remains under the manager's timer and is not chopped here.
        if self._thermal is not None:
            self._account_valve(time.time())
            self._save_model()
