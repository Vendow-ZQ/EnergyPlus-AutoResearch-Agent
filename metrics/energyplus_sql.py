"""Read complete, unit-checked weather-run series from EnergyPlus SQL."""

import math
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from itertools import groupby
from pathlib import Path

from ..energyplus.catalog import ModelError


@contextmanager
def open_outputs(path: Path):
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            yield connection
    except ModelError:
        raise
    except (sqlite3.Error, ValueError, OverflowError) as error:
        raise ModelError(f"Invalid EnergyPlus output in {path.name}: {error}") from error


def output_series(
    connection, name: str, key: str, units: str, frequency: str = "Zone Timestep", *,
    schedule: str = "", window: tuple[datetime, datetime] | None = None,
) -> tuple[list[datetime], list[float], int]:
    request = (name, key, units)
    return output_series_many(connection, [request], frequency, schedule=schedule, window=window)[request]


def _output_dictionary_id(connection, name, key, units, frequency, schedule):
    entries = connection.execute("""
        SELECT ReportDataDictionaryIndex, Units FROM ReportDataDictionary
        WHERE Name=? COLLATE NOCASE AND COALESCE(KeyValue, '')=? COLLATE NOCASE
          AND ReportingFrequency=? AND COALESCE(ScheduleName, '')=? COLLATE NOCASE
    """, (name, key, frequency, schedule)).fetchall()
    if len(entries) != 1 or entries[0][1] != units:
        raise ModelError(f"Expected a unique {frequency} output for {name} [{key or 'meter'}], units {units or 'dimensionless'}.")
    return entries[0][0]


def output_series_many(connection, requests, frequency="Zone Timestep", *, schedule="", window=None):
    """Load multiple variables in one pass over EnergyPlus's unindexed ReportData table."""
    by_id = {_output_dictionary_id(connection, *request, frequency, schedule): request for request in requests}
    if not by_id:
        return {}
    placeholders = ",".join("?" for _ in by_id)
    rows = connection.execute(f"""
        SELECT r.ReportDataDictionaryIndex,t.Year,t.Month,t.Day,t.Hour,t.Minute,t.Interval,r.Value,t.EnvironmentPeriodIndex
        FROM ReportData r JOIN Time t USING (TimeIndex)
        JOIN EnvironmentPeriods e USING (EnvironmentPeriodIndex)
        WHERE r.ReportDataDictionaryIndex IN ({placeholders}) AND e.EnvironmentType=3 AND t.WarmupFlag=0
        ORDER BY r.ReportDataDictionaryIndex,t.TimeIndex
    """, tuple(by_id))
    result = {}
    for identity, members in groupby(rows, key=lambda row: row[0]):
        name, key, units = by_id[identity]
        result[(name, key, units)] = _validated_series((row[1:] for row in members), name, key, window)
    for name, key, units in by_id.values():
        if (name, key, units) not in result:
            raise ModelError(f"Incomplete weather-run coverage for {name} [{key}].")
    return result


def _validated_series(rows, name, key, window):
    times, values = [], []
    interval = environment = None
    for year, month, day, hour, minute, step, value, period in rows:
        stamp = datetime(year, month, day) + timedelta(minutes=hour * 60 + minute - step)
        if window and not window[0] <= stamp < window[1]:
            continue
        if not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < step <= 60:
            raise ModelError(f"Invalid timestep or value for {name} [{key}].")
        if times and (interval != step or environment != period or stamp - times[-1] != timedelta(minutes=step)):
            raise ModelError(f"Missing, overlapping or irregular intervals for {name} [{key}].")
        interval, environment = step, period
        times.append(stamp)
        values.append(value)
    if not times or (window and (times[0], times[-1] + timedelta(minutes=interval)) != window):
        raise ModelError(f"Incomplete weather-run coverage for {name} [{key}].")
    return times, values, interval


def full_year(times: list[datetime], interval: int) -> None:
    year = times[0].year
    if times[0] != datetime(year, 1, 1) or times[-1] + timedelta(minutes=interval) != datetime(year + 1, 1, 1):
        raise ModelError("Annual metrics require complete January–December weather-run data.")


def weighted_hourly_energy(connection, name: str, sources: list[dict], times: list[datetime]) -> list[float]:
    """Aggregate coincident hourly energy in one scan, checking coverage per output key."""
    weights = {source["key"].casefold(): source["weight"] for source in sources}
    by_id = {}
    seen = set()
    entries = connection.execute("""
        SELECT ReportDataDictionaryIndex, KeyValue, Units FROM ReportDataDictionary
        WHERE Name=? COLLATE NOCASE AND ReportingFrequency='Hourly' AND COALESCE(ScheduleName, '')=''
    """, (name,))
    for dictionary_id, key, units in entries:
        normalized = (key or "").casefold()
        if normalized in weights:
            if normalized in seen or units != "J":
                raise ModelError(f"Expected one hourly output in J for {name} [{key}].")
            by_id[dictionary_id] = weights[normalized]
            seen.add(normalized)
    if missing := weights.keys() - seen:
        raise ModelError(f"Missing hourly output {name} for {', '.join(sorted(missing)[:5])}.")
    placeholders = ",".join("?" for _ in by_id)
    rows = connection.execute(f"""
        SELECT t.TimeIndex,t.Year,t.Month,t.Day,t.Hour,t.Minute,t.Interval,r.ReportDataDictionaryIndex,r.Value
        FROM ReportData r JOIN Time t USING (TimeIndex)
        JOIN EnvironmentPeriods e USING (EnvironmentPeriodIndex)
        WHERE r.ReportDataDictionaryIndex IN ({placeholders}) AND e.EnvironmentType=3 AND t.WarmupFlag=0
        ORDER BY t.TimeIndex
    """, tuple(by_id))
    totals = []
    for _, group in groupby(rows, key=lambda row: row[0]):
        samples = {}
        for _, year, month, day, hour, minute, interval, dictionary_id, value in group:
            if dictionary_id in samples or not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0:
                raise ModelError(f"Duplicate or invalid hourly energy for {name}.")
            samples[dictionary_id] = value * by_id[dictionary_id]
        stamp = datetime(year, month, day) + timedelta(minutes=hour * 60 + minute - interval)
        if interval != 60 or len(totals) >= len(times) or stamp != times[len(totals)] or len(samples) != len(by_id):
            raise ModelError(f"Unmatched hourly intervals or keys for {name}.")
        totals.append(math.fsum(samples.values()))
    if len(totals) != len(times):
        raise ModelError(f"Incomplete hourly energy coverage for {name}.")
    return totals


def available_outputs(sql, values: dict) -> dict:
    offset, limit = values.get("offset", 0), values.get("limit", 25)
    needle = values.get("output_contains", "")
    with open_outputs(sql) as connection:
        rows = connection.execute("""
            SELECT Name, COALESCE(KeyValue, ''), Units, ReportingFrequency, IsMeter, COALESCE(ScheduleName, '')
            FROM ReportDataDictionary
            WHERE INSTR(LOWER(Name || ' ' || COALESCE(KeyValue, '')), LOWER(?)) > 0
            ORDER BY Name, KeyValue, ReportingFrequency, ScheduleName LIMIT ? OFFSET ?
        """, (needle, limit + 1, offset)).fetchall()
    fields = ("name", "key", "units", "frequency", "is_meter", "schedule")
    return {"outputs": [dict(zip(fields, row, strict=True)) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None}
