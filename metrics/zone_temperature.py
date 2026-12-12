"""Compare like-for-like Zone Mean Air Temperature series from EnergyPlus SQL."""

import math
import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from ..energyplus.catalog import ModelError


VARIABLE = "Zone Mean Air Temperature"
FREQUENCY = "Zone Timestep"


def temperature_series(path: Path, zone: str) -> list[tuple]:
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            entries = connection.execute(
                """SELECT ReportDataDictionaryIndex, Units FROM ReportDataDictionary
                WHERE Name=? COLLATE NOCASE AND KeyValue=? COLLATE NOCASE AND ReportingFrequency=?
                AND COALESCE(ScheduleName, '')=''""", (VARIABLE, zone, FREQUENCY),
            ).fetchall()
            if len(entries) != 1 or entries[0][1] != "C":
                raise ModelError(f"Expected one unscheduled {FREQUENCY} output in C for {VARIABLE}: {zone}.")
            rows = connection.execute(
                """SELECT t.TimeIndex, e.EnvironmentName, t.SimulationDays, t.Year, t.Month, t.Day,
                          t.Hour, t.Minute, t.Dst, t.Interval, r.Value
                FROM Time t JOIN EnvironmentPeriods e USING (EnvironmentPeriodIndex)
                LEFT JOIN ReportData r ON r.TimeIndex=t.TimeIndex AND r.ReportDataDictionaryIndex=?
                WHERE e.EnvironmentType=3 AND t.WarmupFlag=0 AND t.IntervalType=-1
                ORDER BY t.TimeIndex""", (entries[0][0],),
            ).fetchall()
    except sqlite3.Error as error:
        raise ModelError(f"Unable to read the EnergyPlus SQL output: {error}") from error
    if not rows or len({row[0] for row in rows}) != len(rows) or any(
        not isinstance(row[-2], (float, int)) or not 0 < row[-2] <= 60
        or not isinstance(row[-1], (float, int)) or not math.isfinite(row[-1]) for row in rows
    ):
        raise ModelError(f"Incomplete, duplicate or invalid weather-run timestep data for {zone}.")
    return rows


def compare_zone_temperature(baseline: Path, candidate: Path, zone: str, threshold: float) -> dict:
    control = temperature_series(baseline, zone)
    proposal = temperature_series(candidate, zone)
    if len(control) != len(proposal) or any(x[1:-1] != y[1:-1] for x, y in zip(control, proposal, strict=True)):
        raise ModelError("The two temperature series have different simulation intervals. A delta would be invalid.")

    before, after = summarize_temperature(control, threshold), summarize_temperature(proposal, threshold)
    return {
        "status": "available", "variable": VARIABLE, "frequency": FREQUENCY, "zone": zone,
        "threshold_c": threshold, "intervals": len(control),
        "baseline": before, "candidate": after, "delta_candidate_minus_baseline": {k: after[k] - before[k] for k in before},
    }


def summarize_temperature(rows: list[tuple], threshold: float) -> dict:
    hours = math.fsum(row[-2] for row in rows) / 60
    return {
        "peak_air_temperature_c": max(row[-1] for row in rows),
        "mean_air_temperature_c": math.fsum(row[-1] * row[-2] / 60 for row in rows) / hours,
        "hours_above_threshold": math.fsum(row[-2] / 60 for row in rows if row[-1] > threshold),
        "degree_hours_above_threshold_c_h": math.fsum(max(0, row[-1] - threshold) * row[-2] / 60 for row in rows),
    }


def zone_temperature_metrics(path: Path, zone: str, threshold: float) -> tuple[dict, str]:
    rows = temperature_series(path, zone)
    axis = sha256()
    for row in rows:
        axis.update(json.dumps(row[1:-1]).encode())
        axis.update(b"\n")
    return summarize_temperature(rows, threshold), axis.hexdigest()
