"""Researcher-specified worst-zone objective and optional documented whole-project costs."""
from datetime import timedelta
from math import isfinite

from ..energyplus.catalog import ModelError
from ..metrics.energyplus_sql import open_outputs
from ..metrics.resilience import main_metrics, thermal_series
from ..workspace import workspace_path


def validate_criteria(data, combinations):
    if (set(data) - {"air_threshold_c", "threshold_basis", "cost"} or
            type(data.get("air_threshold_c")) not in (float, int) or not isfinite(data["air_threshold_c"])
            or not isinstance(data.get("threshold_basis"), str) or not data["threshold_basis"].strip()):
        raise ModelError("Supply a finite air threshold and its basis.")
    if "cost" not in data:
        return
    cost = data["cost"]
    if (not isinstance(cost, dict) or any(not isinstance(cost.get(k), str) or not cost[k].strip()
            for k in ("region", "currency", "price_date", "source")) or
            type(cost.get("limit")) not in (float, int) or not isfinite(cost["limit"]) or cost["limit"] <= 0):
        raise ModelError("Document the currency, region, price date, source and positive limit.")
    required = {"+".join(ids) for ids in combinations if ids}
    if not isinstance(cost.get("totals"), dict) or not required.issubset(cost["totals"]):
        raise ModelError("Supply a documented total for each option and each combination.")
    for key in required:
        value = cost["totals"][key]
        if type(value) not in (float, int) or not isfinite(value) or value <= 0:
            raise ModelError("Invalid project cost.")


def evaluate_air(row, run, criteria):
    t0, t1, t2 = run.outage_window()
    window = (t0 - timedelta(hours=24), t2)
    with open_outputs(workspace_path(row["folder"]) / "eplusout.sql") as db:
        zones = {zone: main_metrics(times, values["air"], criteria["air_threshold_c"], t0, t1, t2, 60, time_suffix="")
                 for zone, times, values in thermal_series(db, run.zones, window, index="air")}
    worst = max(zones, key=lambda k: zones[k]["degree_hours_c_h"])
    result = dict(worst_zone=worst, maximum_degree_hours=zones[worst]["degree_hours_c_h"], zones=zones)
    if "cost" in criteria:
        cost = criteria["cost"]
        total = cost["totals"]["+".join(row["options"])] if row["options"] else 0
        result.update(cost=total, feasible=total <= cost["limit"])
    return result


def rank_air(rows):
    return [row["options"] for row in sorted(rows, key=lambda r: r["air"]["maximum_degree_hours"])
            if row["air"].get("feasible", True)]
