"""The repository's HI and SET outage scoring protocol."""

from datetime import timedelta

import numpy as np

from ..energyplus.catalog import ModelError
from .energyplus_sql import output_series_many


THRESHOLDS = {"HI": 32.2, "SET": 30.0}
INTERVAL_MINUTES = 10
SET_PERSON = {"v": 0.1, "met": 1.2, "clo": 0.5, "wme": 0.0,
              "body_surface_area": 1.8258, "position": "sitting"}


def heat_index_c(ta_c, rh):
    """NWS/Rothfusz including Steadman and both humidity adjustments."""
    t = ta_c * 1.8 + 32
    simple = 0.5 * (t + 61 + (t - 68) * 1.2 + rh * 0.094)
    hi = (-42.379 + 2.04901523*t + 10.14333127*rh - 0.22475541*t*rh
          - 0.00683783*t*t - 0.05481717*rh*rh + 0.00122874*t*t*rh
          + 0.00085282*t*rh*rh - 0.00000199*t*t*rh*rh)
    low = (rh < 13) & (t >= 80) & (t <= 112)
    high = (rh > 85) & (t >= 80) & (t <= 87)
    hi -= np.where(low, (13-rh)/4 * np.sqrt(np.maximum(0, (17 - abs(t-95))/17)), 0)
    hi += np.where(high, (rh-85)/10 * (87-t)/5, 0)
    return (np.where((simple + t) / 2 >= 80, hi, simple) - 32) / 1.8


def main_metrics(index, point, threshold, t0, t1, t2, hold_minutes, time_suffix="+08:00"):
    interval = index[1] - index[0]
    outage = (index >= t0) & (index < t1)
    recovery = (index >= t1) & (index < t2)
    preexisting = bool(point[np.searchsorted(index, t0)-1] > threshold)
    above = point > threshold
    step = interval.total_seconds()/3600
    exposure = above[outage]
    crossed = np.flatnonzero(exposure)
    first = 0.0 if preexisting else (step*int(crossed[0]) if crossed.size else None)
    last = 0
    longest = 0
    for hot in exposure:
        last = last + 1 if hot else 0
        longest = max(longest, last)
    consecutive = 0
    recovered = None
    recovery_values = above[recovery]
    hold = int(timedelta(minutes=hold_minutes)/interval)
    for j, hot in enumerate(recovery_values):
        consecutive = 0 if hot else consecutive + 1
        if consecutive >= hold:
            recovered = j - hold + 1
            break
    peak_idx = int(np.argmax(point[outage]))
    peak = point[outage][peak_idx]
    if preexisting:
        first_status = "already_above_at_t0"
    elif first is None:
        first_status = "not_exceeded_during_24h" if t1 - t0 == timedelta(hours=24) else "not_exceeded_during_event"
    else:
        first_status = "exceeded"
    return {
        "degree_hours_c_h": float(step*np.maximum(point[outage]-threshold, 0).sum()),
        "time_to_first_exceedance_h": first,
        "first_exceedance_interval_end_h": step*(int(crossed[0])+1) if crossed.size and not preexisting else None,
        "first_exceedance_status": first_status,
        "first_exceedance_right_censor_h": None if first is not None else (t1-t0).total_seconds()/3600,
        "exceedance_duration_h": step*int(exposure.sum()),
        "longest_exceedance_h": step*longest,
        "recovery_time_h": step*recovered if recovered is not None else None,
        "recovery_confirmation_h": step*(recovered+hold) if recovered is not None else None,
        "recovery_status": "not_recovered_in_72h" if recovered is None else ("already_below_at_restart" if recovered == 0 else "recovered"),
        "recovery_last_confirmable_start_h": (t2-t1).total_seconds()/3600 - hold_minutes/60,
        "re_exceeded_after_recovery": bool(recovery_values[recovered+hold:].any()) if recovered is not None else None,
        "peak_index_c": float(peak),
        "peak_excess_c": float(max(peak-threshold, 0)),
        "peak_interval_start": str(index[outage][peak_idx]) + time_suffix,
        "recovery_window_degree_hours_c_h": float(step*np.maximum(point[recovery]-threshold, 0).sum()),
        "recovery_window_exceedance_duration_h": step*int(above[recovery].sum()),
        "recovery_window_peak_index_c": float(point[recovery].max()),
    }


def thermal_series(connection, zones: list[str], window, *, index: str = "SET"):
    """Yield per-zone thermal series at the same resolution used for outage scoring."""
    def average(values, samples):
        return np.asarray(values, dtype=float).reshape(-1, samples).mean(axis=1)

    if index not in (*THRESHOLDS, "air"):
        raise ModelError("Select one thermal index.")
    use_set = index == "SET"
    air_request = {zone: ("Zone Mean Air Temperature", zone, "C") for zone in zones}
    humidity_request = {zone: ("Zone Air Relative Humidity", zone, "%") for zone in zones if index != "air"}
    radiant_request = {zone: ("Zone Mean Radiant Temperature", zone, "C") for zone in zones if use_set}
    pressure_request = ("Site Outdoor Air Barometric Pressure", "ENVIRONMENT", "Pa")
    requests = [*air_request.values(), *humidity_request.values(), *radiant_request.values()]
    if use_set:
        requests.append(pressure_request)
    readings = output_series_many(connection, requests, window=window)
    if use_set:
        try:
            from pythermalcomfort.models import set_tmp
        except ImportError as error:
            raise ModelError("Install the Agent's pythermalcomfort dependency to calculate SET.") from error
        pressure_times, pressure, pressure_interval = readings[pressure_request]
        if INTERVAL_MINUTES % pressure_interval or not all(p > 0 for p in pressure):
            raise ModelError("Expected positive pressure and a native timestep that divides the 10-minute scoring interval.")
        pressure_10 = average(pressure, INTERVAL_MINUTES // pressure_interval)

    for zone in zones:
        times, air, interval = readings[air_request[zone]]
        if INTERVAL_MINUTES % interval:
            raise ModelError(f"Unsupported thermal output interval for {zone}.")
        samples = INTERVAL_MINUTES // interval
        times_10 = np.array(times[::samples], dtype=object)
        air_10 = average(air, samples)
        if index == "air":
            yield zone, times_10, {"air": air_10}
            continue
        humidity_times, humidity, _ = readings[humidity_request[zone]]
        if humidity_times != times:
            raise ModelError(f"Thermal outputs have mismatched or unsupported time intervals for {zone}.")
        if not all(0 <= value <= 100 for value in humidity):
            raise ModelError(f"Invalid relative humidity for {zone}.")
        humidity_10 = average(humidity, samples)
        indices = {}
        if index == "HI":
            indices["HI"] = heat_index_c(air_10, humidity_10)
        if use_set:
            radiant_times, radiant, _ = readings[radiant_request[zone]]
            if times != pressure_times or times != radiant_times or interval != pressure_interval:
                raise ModelError(f"Thermal outputs have mismatched time intervals for {zone}.")
            indices["SET"] = set_tmp(tdb=air_10, tr=average(radiant, samples), rh=humidity_10,
                                     p_atm=pressure_10, round_output=False, **SET_PERSON).set
        for key, point in indices.items():
            if not np.isfinite(point).all():
                raise ModelError(f"{key} is outside its valid calculation domain for {zone}.")
        yield zone, times_10, indices


def score_resilience(connection, zones: list[str], t0, t1, t2, scenario: str, *, index: str = "SET") -> dict:
    if index not in THRESHOLDS:
        raise ModelError("Select one resilience index.")
    window = (t0 - timedelta(hours=24), t2)
    scores = {}
    for zone, times_10, indices in thermal_series(connection, zones, window, index=index):
        scores[zone] = {}
        for key, point in indices.items():
            summary = main_metrics(times_10, point, THRESHOLDS[key], t0, t1, t2, 60, time_suffix="")
            if scenario == "normal_control":
                for field in list(summary):
                    if field.startswith(("time_to_first", "first_exceedance", "recovery_time", "recovery_confirmation",
                                         "recovery_status", "recovery_last_confirmable", "re_exceeded")):
                        summary[field] = None
            scores[zone][key] = summary
    return {"zones": scores, "thresholds_c": {index: THRESHOLDS[index]},
            "analysis_interval_minutes": INTERVAL_MINUTES,
            "scored_event_intervals": (t1 - t0) // timedelta(minutes=INTERVAL_MINUTES),
            "event_times": {"outage_start": t0.isoformat(), "power_restored": t1.isoformat(), "observation_end": t2.isoformat()}}
